"""A project's storage declaration, ``screph-storage.json`` at the project root.

Screph cleans only what a project declares (DATA-P01: the center never guesses paths). A project
without the file is shown with its disk usage and never cleaned. Example (an automation project)::

    {
      "schema": "screph.project-storage.v1",
      "state_dir": ".local/screph-storage",
      "areas": [
        {"id": "runs", "kind": "runs", "path": ".local/runs"},
        {"id": "scratch", "kind": "scratch", "path": ".local",
         "skip": ["runs", "markup-snapshots", "cache", "state"],
         "skip_name_contains": ["backup"], "skip_folders_named_in": ["*.py"]}
      ],
      "reference_texts": ["AGENTS.md", "docs/**/*.md", ".agents/**/*.md"],
      "reference_json": ["workspaces", "cv", "data", ".local"],
      "reference_roots": ["%LOCALAPPDATA%/Screph/drafts"],
      "pin_index": "diagnostic-frames.jsonl"
    }

``runs``: every child folder is one run; its frames age by the run's newest file (tiers, JPEG for
aged frames, budget). ``run_groups`` names direct child folders containing owner directories,
each with its own run folders (for example ``host/<node>/<run_id>``). ``scratch``: every child folder of ``path`` that is not skipped loses images
older than ``scratch_days``; it is never compressed. ``archive_after_days`` of a ``runs`` area (off
unless declared): a run whose newest file is older goes to the archive as a whole, journals included,
unless something cites, pins or keeps one of its files. ``skip_folders_named_in``: child folders whose
``<path>/<name>`` the project's files of these patterns mention are skipped (state the code uses).

``temp``: every child of ``path`` is disposable output (``temporary.py``): whole children are deleted,
oldest first, by age and when the disk runs low.

An archive of another machine's ``.local`` declares ``"citation_prefix": ".local"`` and areas relative
to the archive root (``"runs"``; ``"."`` for its scratch folders): its own receipts and Screph data cite
its files as ``.local/<path>``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any

DECLARATION_NAME = "screph-storage.json"
DECLARATION_SCHEMA = "screph.project-storage.v1"
AREA_KINDS = ("runs", "scratch", "temp")
DEFAULT_FAILURE_WORDS = ("unknown", "unconfirmed", "mismatch", "error", "fail", "timeout", "stuck",
                         "lost", "unexpected", "refused", "blocked", "denied")
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


@dataclass(frozen=True)
class StorageArea:
    area_id: str
    kind: str
    path: str
    skip: tuple[str, ...] = ()
    skip_name_contains: tuple[str, ...] = ()
    skip_folders_named_in: tuple[str, ...] = ()
    failure_words: tuple[str, ...] = DEFAULT_FAILURE_WORDS
    run_groups: tuple[str, ...] = ()
    archive_after_days: float | None = None


@dataclass(frozen=True)
class ProjectStorage:
    root: Path
    areas: tuple[StorageArea, ...]
    state_dir: str = ".screph-storage"
    reference_texts: tuple[str, ...] = ()
    reference_json: tuple[str, ...] = ()
    reference_roots: tuple[str, ...] = ()
    pin_index: str = ""
    citation_prefix: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def state_path(self) -> Path:
        return self.root / self.state_dir

    def area_path(self, area: StorageArea) -> Path:
        return self.root / area.path

    def citation_anchors(self) -> tuple[tuple[str, bool], ...]:
        """How others cite this project's files: (anchor, strip). A citation ``<anchor>/<rest>`` names
        ``<rest>`` below the root when ``strip``, else ``<anchor>/<rest>``.

        - ``citation_prefix`` (an archive of another machine's ``.local`` is cited as ``.local/...``),
          otherwise the first folder of every area path (``.local`` of ``.local/runs``);
        - the root's own parent and name (``archive/node-1/...`` in a document).
        """
        anchors = [(self.citation_prefix, True)] if self.citation_prefix else [
            (Path(area.path).parts[0], False) for area in self.areas if Path(area.path).parts]
        anchors.append((f"{self.root.parent.name}/{self.root.name}", True))
        return tuple(dict.fromkeys(anchors))

    def expanded_reference_roots(self) -> tuple[Path, ...]:
        return tuple(Path(os.path.expandvars(value)).expanduser() for value in self.reference_roots)


def _relative(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty relative path.")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{name} must stay inside the project: {value!r}.")
    return path.as_posix()


def _strings(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{name} must be a list of strings.")
    return tuple(value)


def load_declaration(project: str | Path) -> ProjectStorage | None:
    """The project's declaration, or None when it has none. A broken file raises."""
    root = Path(project).absolute()
    path = root / DECLARATION_NAME
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != DECLARATION_SCHEMA:
        raise ValueError(f"{path} is not a {DECLARATION_SCHEMA} declaration.")
    areas, seen = [], set()
    for index, raw in enumerate(payload.get("areas") or []):
        if not isinstance(raw, dict):
            raise ValueError(f"areas[{index}] must be an object.")
        area_id = str(raw.get("id") or "")
        if not _ID.fullmatch(area_id) or area_id in seen:
            raise ValueError(f"areas[{index}].id must be a unique lowercase id.")
        seen.add(area_id)
        kind = raw.get("kind")
        if kind not in AREA_KINDS:
            raise ValueError(f"areas[{index}].kind must be one of {', '.join(AREA_KINDS)}.")
        run_groups = _strings(raw.get("run_groups"), f"areas[{index}].run_groups")
        if run_groups and kind != "runs":
            raise ValueError(f"areas[{index}].run_groups is only for runs areas.")
        if any(group in (".", "..") or "/" in group or "\\" in group or Path(group).anchor
               for group in run_groups):
            raise ValueError(f"areas[{index}].run_groups must name direct child folders.")
        archive_after = raw.get("archive_after_days")
        if archive_after is not None and (kind != "runs" or type(archive_after) not in (int, float)
                                          or archive_after <= 0):
            raise ValueError(f"areas[{index}].archive_after_days must be a positive number of a runs area.")
        areas.append(StorageArea(
            area_id=area_id, kind=kind, path=_relative(raw.get("path"), f"areas[{index}].path"),
            skip=_strings(raw.get("skip"), "skip"),
            skip_name_contains=_strings(raw.get("skip_name_contains"), "skip_name_contains"),
            skip_folders_named_in=_strings(raw.get("skip_folders_named_in"), "skip_folders_named_in"),
            failure_words=_strings(raw.get("failure_words"), "failure_words") or DEFAULT_FAILURE_WORDS,
            run_groups=run_groups, archive_after_days=archive_after))
    if not areas:
        raise ValueError(f"{path} declares no areas.")
    state_dir = _relative(payload.get("state_dir", ".screph-storage"), "state_dir")
    for area in areas:
        if Path(state_dir).is_relative_to(area.path) and area.kind == "runs":
            raise ValueError("state_dir cannot lie inside a runs area.")
    pin_index = payload.get("pin_index", "")
    if not isinstance(pin_index, str):
        raise ValueError("pin_index must be a file name.")
    prefix = payload.get("citation_prefix", "")
    if prefix:
        prefix = _relative(prefix, "citation_prefix")
    return ProjectStorage(
        root=root, areas=tuple(areas), state_dir=state_dir,
        reference_texts=_strings(payload.get("reference_texts"), "reference_texts"),
        reference_json=tuple(_relative(item, "reference_json") for item in
                             _strings(payload.get("reference_json"), "reference_json")),
        reference_roots=_strings(payload.get("reference_roots"), "reference_roots"),
        pin_index=pin_index, citation_prefix=prefix)


def load_declaration_safe(project: str | Path) -> ProjectStorage | None:
    """The declaration, or None when it is missing or broken (shown as "usage only", never cleaned)."""
    try:
        return load_declaration(project)
    except (OSError, ValueError):
        return None


def discover_projects(projects_dir: str | Path) -> list[Path]:
    """Folders directly inside Screph's projects folder (declared or not), sorted by name."""
    root = Path(projects_dir)
    if not root.is_dir():
        return []
    return sorted((entry for entry in root.iterdir() if entry.is_dir() and not entry.name.startswith(".")
                   and not entry.is_symlink()), key=lambda entry: entry.name.casefold())
