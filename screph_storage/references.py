"""Paths into a project's managed areas that anything else cites: such files are never touched.

Frames Screph uses — on a timeline, as a template source or any other way — must survive
unchanged. A file or folder is cited when its path below the project appears in
- any JSON in Screph's data directory and in its sibling ``ScrephData*`` folders (projects,
  timeline states, autosaved sessions, artifacts, other Screph instances),
- any JSON in the declaration's ``reference_roots`` and ``reference_json`` folders,
- the declaration's ``reference_texts`` (docs, skills).
The project's own runs areas and its state folder are not sources: a run's receipt names its own
frames. A cited folder (a timeline's directory source) protects everything below it. When any source
cannot be read the scan is incomplete and a pass must touch nothing.

Reading every JSON is costly (hundreds of thousands of files in a large project), so the text of each
source is reduced to its citations once and cached by size and modification time in
``<state_dir>/reference-cache.sqlite3``.
"""

from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Iterable

from .declaration import ProjectStorage
from .walk import walk_files

_STOP = "\\s\"'`<>|()\\[\\]{},;"


class References:
    """``too_broad``: managed area roots and their parents. ``text_broad``: declared run group
    roots mentioned as output directories in documentation; JSON citations still protect them."""

    def __init__(self, too_broad: Iterable[str] = (), *, text_broad: Iterable[str] = ()) -> None:
        self.exact: set[str] = set()
        self.globs: list[str] = []
        self.sources = 0
        self.unreadable: list[str] = []
        self.too_broad = {value.replace("\\", "/").strip("/").casefold() for value in too_broad}
        self.text_broad = {value.replace("\\", "/").strip("/").casefold() for value in text_broad}

    @property
    def complete(self) -> bool:
        return not self.unreadable

    def add(self, relative: str, *, text_source: bool = False) -> None:
        """``relative``: a path below the project, any slashes and case."""
        value = re.sub("/+", "/", relative.replace("\\", "/")).strip("/").rstrip(".:").casefold()
        parts = value.split("/")
        if (not value or value in self.too_broad
                or (text_source and value in self.text_broad) or any(c in parts[0] for c in "*?[")):
            return
        if any(c in value for c in "*?["):
            # A glob over a whole folder (".local/runs/*") names no particular file: the part with
            # the wildcard must keep at least three literal characters (".local/runs/probe-1201*").
            literal = re.split(r"[*?\[]", value)[0]
            if len(literal.rsplit("/", 1)[-1]) < 3:
                return
            self.globs.append(value)
        else:
            self.exact.add(value)

    def cites(self, relative: str) -> bool:
        """``relative``: casefolded posix path below the project."""
        parts = relative.split("/")
        ancestors = ["/".join(parts[:index]) for index in range(1, len(parts) + 1)]
        if any(value in self.exact for value in ancestors):
            return True
        return any(fnmatch.fnmatchcase(value, pattern) for pattern in self.globs for value in ancestors)


_SEPARATOR = r"(?:\\\\|\\|/)+"


class _Extractor:
    """Citations of paths that start with an anchor; ``ProjectStorage.citation_anchors`` gives them as
    (anchor, strip). A stripped anchor is removed from the citation, the others stay its first folder."""

    def __init__(self, anchors: Iterable[tuple[str, bool]]) -> None:
        self.anchors = {anchor.replace("\\", "/").strip("/").casefold(): strip for anchor, strip in anchors if anchor}
        alternatives = "|".join(_SEPARATOR.join(re.escape(part) for part in anchor.split("/"))
                                for anchor in sorted(self.anchors, key=len, reverse=True))
        self.pattern = re.compile(rf"(?<![\w.-])({alternatives}){_SEPARATOR}([^{_STOP}]+)", re.IGNORECASE)
        self.needles = tuple(anchor.rsplit("/", 1)[-1].encode("utf-8") for anchor in self.anchors)
        self.signature = json.dumps(sorted(self.anchors.items()))

    def _value(self, anchor: str, rest: str) -> str:
        return rest if self.anchors[anchor] else anchor + "/" + rest

    def citations(self, data: bytes) -> list[str]:
        lowered = data.lower()
        if not any(needle in lowered for needle in self.needles):
            return []
        found = []
        for match in self.pattern.finditer(data.decode("utf-8", errors="replace")):
            anchor = re.sub("/+", "/", match.group(1).replace("\\", "/")).casefold()
            rest = re.sub("/+", "/", match.group(2).replace("\\", "/"))
            if anchor not in self.anchors:
                continue
            found.append(self._value(anchor, rest))
            # A nested anchor (a project inside another project's .local): every tail counts.
            lowered_rest = "/" + rest.casefold()
            for nested in self.anchors:
                marker = "/" + nested + "/"
                start = lowered_rest.find(marker)
                while start >= 0:
                    found.append(self._value(nested, ("/" + rest)[start + len(marker):]))
                    start = lowered_rest.find(marker, start + 1)
        return found


class _Cache:
    """Citations per source file by size and modification time; emptied when the anchors change."""

    def __init__(self, path: Path | None, signature: str) -> None:
        self.path = path
        self.rows: dict[str, tuple[int, int, str]] = {}
        self.seen: set[str] = set()
        self.connection = None
        self.changed: list[tuple[str, int, int, str]] = []
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.connection = self._open(path, signature)
        except sqlite3.DatabaseError:
            path.unlink(missing_ok=True)
            self.connection = self._open(path, signature)

    def _open(self, path: Path, signature: str):
        connection = sqlite3.connect(path)
        connection.execute("create table if not exists sources "
                           "(path text primary key, size integer, mtime integer, citations text)")
        connection.execute("create table if not exists meta (key text primary key, value text)")
        row = connection.execute("select value from meta where key = 'anchors'").fetchone()
        if row is None or row[0] != signature:
            with connection:
                connection.execute("delete from sources")
                connection.execute("insert or replace into meta values ('anchors', ?)", (signature,))
        self.rows = {row[0]: (row[1], row[2], row[3]) for row in
                     connection.execute("select path, size, mtime, citations from sources")}
        return connection

    def get(self, key: str, size: int, mtime: int) -> list[str] | None:
        self.seen.add(key)
        row = self.rows.get(key)
        if row is None or row[0] != size or row[1] != mtime:
            return None
        return json.loads(row[2]) if row[2] else []

    def put(self, key: str, size: int, mtime: int, citations: list[str]) -> None:
        if self.connection is not None:
            self.changed.append((key, size, mtime, json.dumps(citations) if citations else ""))

    def close(self) -> None:
        if self.connection is None:
            return
        with self.connection:
            self.connection.executemany("insert or replace into sources values (?, ?, ?, ?)", self.changed)
            gone = [(key,) for key in self.rows if key not in self.seen]
            self.connection.executemany("delete from sources where path = ?", gone)
        self.connection.close()


def scan_references(project: ProjectStorage, *, data_dirs: Iterable[Path] = (),
                    use_cache: bool = True) -> References:
    """Every citation of a path inside ``project`` from the sources listed in the module docstring.
    ``data_dirs``: Screph data folders (``StorageSettings.reference_data_dirs``)."""
    root = project.root
    broad = set()
    for area in project.areas:
        parts = Path(area.path).parts
        broad |= {"/".join(parts[:index]) for index in range(1, len(parts) + 1)}
    text_broad = {(Path(area.path) / group).as_posix() for area in project.areas
                  for group in area.run_groups}
    references = References(broad, text_broad=text_broad)
    extractor = _Extractor(project.citation_anchors())
    cache = _Cache(project.state_path / "reference-cache.sqlite3" if use_cache else None, extractor.signature)
    own_skip = [project.area_path(area) for area in project.areas if area.kind in ("runs", "temp")] + [project.state_path]

    def read(path: Path, info: os.stat_result, *, text_source: bool = False) -> None:
        key = os.path.normcase(str(path))
        citations = cache.get(key, info.st_size, info.st_mtime_ns)
        if citations is None:
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                return
            except OSError:
                references.unreadable.append(str(path))
                return
            citations = extractor.citations(data)
            cache.put(key, info.st_size, info.st_mtime_ns, citations)
        references.sources += 1
        for value in citations:
            references.add(value, text_source=text_source)

    try:
        for pattern in project.reference_texts:
            for path in sorted(root.glob(pattern)):
                if path.is_file():
                    read(path, path.stat(), text_source=path.suffix.casefold() != ".json")
        json_roots = [root / folder for folder in project.reference_json]
        screph_roots: list[Path] = []
        for data_dir in data_dirs:
            data_dir = Path(data_dir)
            if data_dir.is_dir():
                screph_roots.append(data_dir)
                screph_roots += sorted(path for path in data_dir.parent.glob("ScrephData*")
                                       if path.is_dir() and path != data_dir)
        screph_roots += [path for path in project.expanded_reference_roots() if path.is_dir()]
        unique: dict[str, Path] = {}
        for source_root in json_roots + screph_roots:
            unique.setdefault(os.path.normcase(str(source_root.absolute())), source_root)
        for source_root in unique.values():
            if any(source_root.absolute().is_relative_to(path.absolute()) for path in own_skip):
                continue  # a listed data folder may be the runs area itself: its receipts name own frames
            # Inside the project only the listed folders count; the project is skipped elsewhere.
            skip = own_skip + ([] if source_root.is_relative_to(root) else [root])
            folder_errors: list[str] = []
            for path, info in walk_files(source_root, skip=skip, errors=folder_errors):
                if path.suffix.casefold() == ".json":
                    read(path, info)
            references.unreadable += folder_errors
    finally:
        cache.close()
    return references
