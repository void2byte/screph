"""An old folder (a run, a dialogue) as one compressed file.

``<state_dir>/archive/<path below the project>.tar.xz`` holds every file of the folder and, as its last
member, the list of them with sizes, times and SHA-256. The small record beside it, ``<path>.json``, is
what lists read; they never open the archive.

The record's ``state`` makes an interruption harmless, because at every moment one copy is the owner:

- no record: the folder is the owner, an archive beside it is a copy whose packing had not finished;
- ``packed``: the archive is complete and checked, the folder is on its way to the trash;
- ``archived``: the archive is the owner;
- ``restoring``: the archive is the owner until the folder is back in place.

``_settle`` reads these states before every operation. A folder that appeared beside its archive and
lacks some of its files is a conflict: both stay, nothing is guessed. Only ``delete`` removes an
archive for good. ``<path>.returned`` notes when a person returned a folder: its period starts anew.

Format, measured on copies of real folders: thousands of small JSON files that repeat each other take
1-2 % as tar.xz, 10-60 % as tar.gz and 18-60 % as zip. Preset 3 costs a third of the processor time
of preset 6 and gives nearly the same size.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import io
import json
import logging
import lzma
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tarfile
import time
from typing import Any, Callable, Iterator
import zlib

from . import space
from .declaration import ProjectStorage
from .locks import retried, wait_lock
from .trash import TrashBatch, discard
from .walk import is_link, long_path, remove_tree

RECORD_SCHEMA = "screph.storage-archive.v1"
ARCHIVE_SUFFIX = ".tar.xz"
PRESET = 3
WAIT_S = 120.0
_CONTENTS = "contents.json"
_FILES = "files/"
_CHUNK = 1 << 20
_RETURNED = ".returned"
_OWN_SUFFIXES = (ARCHIVE_SUFFIX + ".part", ".json.part", ARCHIVE_SUFFIX, ".json", ".restoring", _RETURNED)
_FORBIDDEN = (":", "\\") if os.name == "nt" else ()  # ordinary letters of a name elsewhere
_UNREADABLE = (lzma.LZMAError, tarfile.TarError, EOFError, ValueError, KeyError, TypeError)
logger = logging.getLogger(__name__)


class ArchiveError(RuntimeError):
    """``reason``: missing, archived, conflict, changed, needed, busy, link, special, damaged, version."""

    def __init__(self, reason: str, path: str) -> None:
        super().__init__(f"{reason}: {path}")
        self.reason = reason
        self.path = path


def archive_root(project: ProjectStorage) -> Path:
    return project.state_path / "archive"


def archive_path(project: ProjectStorage, relative: str) -> Path:
    return archive_root(project) / (_checked(relative) + ARCHIVE_SUFFIX)


def _record_path(project: ProjectStorage, relative: str) -> Path:
    return archive_root(project) / (_checked(relative) + ".json")


def _checked(relative: str) -> str:
    path = PurePosixPath(relative)
    if not path.parts or path.is_absolute() or ".." in path.parts or any(sign in relative for sign in _FORBIDDEN):
        raise ValueError(f"{relative!r} is not a path below the project.")
    return path.as_posix()


def record(project: ProjectStorage, relative: str) -> dict[str, Any] | None:
    return _read_record(_record_path(project, relative))


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(Path(long_path(path)).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise ArchiveError("damaged", str(path)) from error
    if not isinstance(payload, dict) or payload.get("schema") != RECORD_SCHEMA:
        raise ArchiveError("version", str(path))
    return payload


def record_files(project: ProjectStorage) -> list[os.DirEntry]:
    """Directory entries of the records, so that a list can skip the unchanged ones by their time."""
    found, pending = [], [archive_root(project)]
    while pending:
        try:
            with os.scandir(long_path(pending.pop())) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if not entry.name.endswith(".restoring"):
                            pending.append(Path(entry.path))
                    elif entry.name.endswith(".json"):
                        found.append(entry)
        except FileNotFoundError:
            continue
    return found


def records(project: ProjectStorage, *, broken: Callable[[str, str], None] | None = None) -> list[dict[str, Any]]:
    """Every archived folder, oldest first. A record that cannot be read is left out; ``broken(path, reason)``
    hears about it, with the path the folder had below the project."""
    found, root = [], long_path(archive_root(project))
    for entry in record_files(project):
        try:
            row = _read_record(Path(entry.path))
        except (OSError, ArchiveError) as error:
            if broken is not None:
                broken(Path(os.path.relpath(entry.path, root)).as_posix().removesuffix(".json"), str(error))
            continue
        if row is not None:
            found.append(row)
    return sorted(found, key=lambda row: (row["changed_at"], row["path"]))


def archived_bytes(project: ProjectStorage) -> int:
    """Bytes of the archives themselves: one directory scan."""
    total, pending = 0, [archive_root(project)]
    while pending:
        try:
            with os.scandir(long_path(pending.pop())) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                    elif entry.name.endswith(ARCHIVE_SUFFIX):
                        total += entry.stat(follow_symlinks=False).st_size
        except FileNotFoundError:
            continue
    return total


def contents(project: ProjectStorage, relative: str) -> dict[str, Any]:
    """The full file list of an archive. Reads the whole archive."""
    path = archive_path(project, relative)
    try:
        for name, stream, _ in _members(path):
            if name == _CONTENTS:
                return json.loads(stream.read())
    except _UNREADABLE as error:
        raise ArchiveError("damaged", str(path)) from error
    raise ArchiveError("damaged", str(path))


def read_files(project: ProjectStorage, relative: str, names: tuple[str, ...] | None = None
               ) -> Iterator[tuple[str, bytes]]:
    """(path inside the folder, data) of an archive's files without unpacking it to the disk.
    ``names``: only files with these names."""
    for name, stream, is_folder in _members(archive_path(project, relative)):
        if not is_folder and name.startswith(_FILES) and (names is None or PurePosixPath(name).name in names):
            yield name[len(_FILES):], stream.read()


def inside_archived(project: ProjectStorage, relative: str) -> bool:
    """Whether a folder above this path is in the archive now."""
    return any(os.path.isfile(long_path(_record_path(project, parent.as_posix())))
               for parent in PurePosixPath(_checked(relative)).parents if parent.parts)


def returned_at(project: ProjectStorage, relative: str) -> float:
    """When a person returned the folder from the archive or the trash; 0 when nobody did."""
    try:
        return os.stat(long_path(_returned_path(project, relative))).st_mtime
    except FileNotFoundError:
        return 0.0


def unreliable_archive(project: ProjectStorage, relative: str, batch: str) -> str:
    """Why the originals of ``batch`` must stay in the trash: the archive made from them is damaged or gone.
    "" when it is whole, was made from a later version, or a person returned or deleted the folder."""
    try:
        saved = record(project, relative)
        if saved is None or saved["trash_batch"] != batch:
            return ""
        with open(long_path(archive_path(project, relative)), "rb") as stream:
            return "" if _digest(stream) == saved["sha256"] else "the archive is damaged"
    except FileNotFoundError:
        return "the archive is gone"
    except (ArchiveError, KeyError):
        return "the record of the archive is damaged"
    except OSError as error:
        return f"the archive cannot be read: {error}"


def pack(project: ProjectStorage, folder: str | Path, trash: TrashBatch, *, area_id: str = "",
         describe: Callable[[], dict[str, Any] | None] | None = None, now: float | None = None) -> dict[str, Any]:
    """Replace a folder by its archive; the folder itself goes to the trash. ``describe`` gives the
    owner's own part of the record, or None when the folder is needed after all: a plan can be minutes
    old. Raises ``ArchiveError``, with the folder left in place, when the folder is in use, changes
    meanwhile or holds a link."""
    folder = Path(folder).absolute()
    relative = _checked(folder.relative_to(project.root).as_posix())
    with _exclusive(project, relative):
        state = _settle(project, relative)
        if state != "folder":
            raise ArchiveError(state, relative)
        before = _tree(folder)
        data = describe() if describe is not None else {}
        if data is None:
            raise ArchiveError("needed", relative)
        target = archive_path(project, relative)
        os.makedirs(long_path(target.parent), exist_ok=True)
        part = _part(target)
        try:
            listed, digest = _write(part, folder, before)
            _verify(part, listed)
            os.replace(long_path(part), long_path(target))
        except BaseException:
            _unlink(part)
            raise
        files = listed["files"]
        kinds: dict[str, list[int]] = {}
        for name, size, *_ in files:
            row = kinds.setdefault(PurePosixPath(name).suffix.lower(), [0, 0])
            row[0] += 1
            row[1] += size
        changed_at = max((row[2] for row in files), default=os.stat(long_path(folder)).st_mtime_ns) / 1e9
        saved = dict(
            schema=RECORD_SCHEMA, path=relative, area_id=area_id, state="packed", changed_at=changed_at,
            archived_at=datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).isoformat(
                timespec="seconds"),
            files=len(files), bytes=sum(row[1] for row in files), kinds=kinds,
            archive_bytes=os.stat(long_path(target)).st_size, sha256=digest,
            trash_batch=trash.directory.name, data=data)
        _write_json(_record_path(project, relative), saved)
        # The folder is compared once more after the move: a file written in between moves it back.
        if _tree(folder) != before:
            _drop_soon(project, relative)
            raise ArchiveError("changed", relative)
        try:
            moved = retried(lambda: trash.put(folder, action="archive", replacement=target, size=saved["bytes"]))
        except PermissionError as error:
            _drop_soon(project, relative)
            raise ArchiveError("busy", relative) from error
        if _tree(moved) != before:
            retried(lambda: os.rename(long_path(moved), long_path(folder)))
            _drop_soon(project, relative)
            raise ArchiveError("changed", relative)
        saved["state"] = "archived"
        _write_json(_record_path(project, relative), saved)
        _unlink(_returned_path(project, relative))
    space.adjust(project, live=-saved["bytes"], archive=saved["archive_bytes"], trash=saved["bytes"])
    return saved


def restore(project: ProjectStorage, relative: str, *, wait_s: float = WAIT_S) -> Path:
    """Put an archived folder back and drop its archive. A folder already back in place is not an error:
    another process may have restored it a moment ago."""
    relative = _checked(relative)
    folder = project.root / relative
    with _exclusive(project, relative, wait_s):
        state = _settle(project, relative)
        if state == "folder":
            return folder
        if state != "archived":
            raise ArchiveError(state, relative)
        saved = record(project, relative)
        _write_json(_record_path(project, relative), {**saved, "state": "restoring"})
        temporary = _unpacked(archive_path(project, relative))
        try:
            _extract(archive_path(project, relative), temporary)
        except _UNREADABLE as error:
            shutil.rmtree(long_path(temporary), ignore_errors=True)
            raise ArchiveError("damaged", relative) from error
        except BaseException:
            shutil.rmtree(long_path(temporary), ignore_errors=True)
            raise
        os.makedirs(long_path(folder.parent), exist_ok=True)
        # A scanner may hold a file that was written a moment ago.
        retried(lambda: os.rename(long_path(temporary), long_path(folder)))
        _note_return(project, relative)
        _drop_soon(project, relative)
    space.adjust(project, live=saved["bytes"], archive=-saved["archive_bytes"])
    return folder


def delete(project: ProjectStorage, relative: str, *, wait_s: float = WAIT_S) -> int:
    """Remove an archive for good, together with its originals that still wait in the trash. Returns the
    bytes freed. Only an explicit command of the person comes here."""
    relative = _checked(relative)
    with _exclusive(project, relative, wait_s):
        saved = record(project, relative)
        if saved is None:
            raise ArchiveError("missing", relative)
        if _settle(project, relative) == "folder":
            raise ArchiveError("folder", relative)
        trashed = discard(project, relative)
        # The record goes last: an interrupted deletion stays visible and can be repeated.
        _unlink(archive_path(project, relative))
        _unlink(_record_path(project, relative))
    space.adjust(project, archive=-saved["archive_bytes"], trash=-trashed)
    return saved["archive_bytes"] + trashed


def reclaim(project: ProjectStorage, relative: str, batch: str, move, size: int) -> bool:
    """For the trash: ``move`` returns the original of ``batch`` (``size`` bytes) to its place and the
    archive made from it goes. False, with nothing moved, when the archive came from a later version of the
    folder. A damaged record names no version: the folder returns and ``_settle`` compares it with the
    archive."""
    freed = 0
    with _exclusive(project, relative):
        try:
            saved = record(project, relative)
        except ArchiveError as error:
            if error.reason != "damaged":
                return False
            saved = None
        if saved is not None:
            if saved["trash_batch"] != batch:
                return False
            # A stop between the move and the end leaves the folder whole and named as the owner.
            _write_json(_record_path(project, relative), {**saved, "state": "restoring"})
            freed = saved["archive_bytes"]
        move()
        _note_return(project, relative)
        if saved is not None:
            _drop_soon(project, relative)  # made from this very folder, so nothing is compared
        else:
            try:
                _settle(project, relative)
            except (ArchiveError, OSError):
                logger.warning("the archive of a returned folder stays beside it: %s", relative, exc_info=True)
    space.adjust(project, live=size, archive=-freed, trash=-size)
    return True


def settle(project: ProjectStorage) -> dict[str, int]:
    """Finish what an interrupted packing or return left behind; counts of the states found."""
    counts: dict[str, int] = {}
    root, found, pending = archive_root(project), {}, [archive_root(project)]
    while pending:
        folder = pending.pop()
        try:
            names = [(entry.name, entry.is_dir(follow_symlinks=False)) for entry in os.scandir(long_path(folder))]
        except FileNotFoundError:
            continue
        for name, is_folder in names:
            suffix = next((item for item in _OWN_SUFFIXES if name.endswith(item)), "")
            if suffix:
                relative = (folder / name.removesuffix(suffix)).relative_to(root).as_posix()
                found.setdefault(relative, set()).add(suffix)
            elif is_folder:
                pending.append(folder / name)
    for relative, suffixes in found.items():
        present = os.path.isdir(long_path(project.root / relative))
        try:
            if _RETURNED in suffixes and not present:
                _unlink(_returned_path(project, relative))  # nobody needs the period of a folder that is gone
            suffixes.discard(_RETURNED)
            if not suffixes:
                continue
            if (suffixes == {".json", ARCHIVE_SUFFIX} and not present
                    and record(project, relative)["state"] == "archived"):
                continue
            with _exclusive(project, relative, 0.0):
                state = _settle(project, relative)
        except ArchiveError as error:
            state = error.reason
        except OSError:
            state = "damaged"
        counts[state] = counts.get(state, 0) + 1
    return counts


def _settle(project: ProjectStorage, relative: str) -> str:
    """Who owns the content now: ``folder``, ``archived``, ``conflict`` or ``missing``."""
    target, folder = archive_path(project, relative), project.root / relative
    _unlink(_part(target))
    _unlink(_part(_record_path(project, relative)))
    remove_tree(_unpacked(target))
    present, packed = os.path.isdir(long_path(folder)), os.path.isfile(long_path(target))
    try:
        saved = record(project, relative)
    except ArchiveError as error:
        if not present or error.reason != "damaged":
            raise
        saved = None  # it names no owner, so the archive itself is compared with the folder
    if not present:
        if saved is None or not packed:
            return "missing"
        if saved["state"] != "archived":
            _write_json(_record_path(project, relative), {**saved, "state": "archived"})
        return "archived"
    if not packed:
        _drop(project, relative)  # nothing but the folder holds the content
        return "folder"
    if saved is not None and saved["state"] == "archived":
        return "conflict"
    if not all(os.path.isfile(long_path(folder / row[0])) for row in contents(project, relative)["files"]):
        return "conflict"
    _drop(project, relative)
    return "folder"


def _drop(project: ProjectStorage, relative: str) -> None:
    _unlink(_record_path(project, relative))
    _unlink(archive_path(project, relative))


def _drop_soon(project: ProjectStorage, relative: str) -> None:
    """The folder is in place already: an archive somebody reads at the moment waits for the next pass."""
    try:
        _drop(project, relative)
    except OSError:
        logger.warning("an archive that is not needed any more is left for the next pass: %s", relative, exc_info=True)


def _returned_path(project: ProjectStorage, relative: str) -> Path:
    return archive_root(project) / (_checked(relative) + _RETURNED)


def _note_return(project: ProjectStorage, relative: str) -> None:
    path = long_path(_returned_path(project, relative))
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii"):
            pass
    except OSError:
        logger.warning("the return is not noted: %s", relative, exc_info=True)


@contextmanager
def _exclusive(project: ProjectStorage, relative: str, wait_s: float = WAIT_S):
    # Shared buckets instead of a lock per folder: lock files cannot be removed safely.
    bucket = zlib.crc32(relative.casefold().encode("utf-8")) & 0xFF
    stream = wait_lock(archive_root(project) / "locks" / f"{bucket:02x}.lock", wait_s)
    if stream is None:
        raise ArchiveError("busy", relative)
    try:
        yield
    except PermissionError as error:  # a file of the folder or of the archive is open somewhere
        raise ArchiveError("busy", relative) from error
    finally:
        stream.close()


def _tree(folder: Path) -> tuple[tuple[str, ...], tuple[tuple[str, int, int], ...]]:
    """Folders and files (path, size, time). Unlike ``walk_files`` nothing is skipped: what cannot be
    packed is refused."""
    folders, files, pending = [], [], [""]
    root = long_path(folder)
    if is_link(os.lstat(root)):
        raise ArchiveError("link", str(folder))
    while pending:
        parent = pending.pop()
        with os.scandir(os.path.join(root, *parent.split("/")) if parent else root) as entries:
            for entry in entries:
                name = f"{parent}/{entry.name}" if parent else entry.name
                info = os.lstat(entry.path)
                if is_link(info):
                    raise ArchiveError("link", name)
                if stat.S_ISDIR(info.st_mode):
                    folders.append(name)
                    pending.append(name)
                elif stat.S_ISREG(info.st_mode):
                    files.append((name, info.st_size, info.st_mtime_ns))
                else:
                    raise ArchiveError("special", name)
    return tuple(sorted(folders)), tuple(sorted(files, key=lambda row: (PurePosixPath(row[0]).suffix.lower(), row[0])))


class _Hashed(io.RawIOBase):
    def __init__(self, stream) -> None:
        self._stream = stream
        self.digest = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        data = self._stream.read(size)
        self.digest.update(data)
        return data

    def write(self, data) -> int:
        self.digest.update(data)
        return self._stream.write(data)


def _write(part: Path, folder: Path, tree) -> tuple[dict[str, Any], str]:
    folders, files = tree
    listed = dict(folders=list(folders), files=[])
    with open(long_path(part), "wb") as raw:
        whole = _Hashed(raw)
        with lzma.LZMAFile(whole, "w", preset=PRESET) as packed, tarfile.open(
                fileobj=packed, mode="w|", format=tarfile.PAX_FORMAT) as archive:
            for name in folders:
                member = tarfile.TarInfo(_FILES + name)
                member.type = tarfile.DIRTYPE
                archive.addfile(member)
            for name, size, modified in files:
                member = tarfile.TarInfo(_FILES + name)
                member.size, member.mtime = size, modified // 10**9
                try:
                    with open(long_path(folder / name), "rb") as stream:
                        source = _Hashed(stream)
                        archive.addfile(member, source)
                except FileNotFoundError as error:
                    raise ArchiveError("changed", name) from error
                except PermissionError as error:
                    raise ArchiveError("busy", name) from error
                except OSError as error:
                    if error.errno is None:  # tarfile: the file became shorter
                        raise ArchiveError("changed", name) from error
                    raise
                listed["files"].append([name, size, modified, source.digest.hexdigest()])
            text = json.dumps(listed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            member = tarfile.TarInfo(_CONTENTS)
            member.size = len(text)
            archive.addfile(member, io.BytesIO(text))
        raw.flush()
        os.fsync(raw.fileno())
    return listed, whole.digest.hexdigest()


def _members(path: Path) -> Iterator[tuple[str, Any, bool]]:
    """(name, stream, whether it is a folder), in the archive's order."""
    with lzma.open(long_path(path)) as packed, tarfile.open(fileobj=packed, mode="r|") as archive:
        for member in archive:
            yield member.name, None if member.isdir() else archive.extractfile(member), member.isdir()


def _verify(part: Path, listed: dict[str, Any]) -> None:
    expected = {name: digest for name, _, _, digest in listed["files"]}
    try:
        for name, stream, is_folder in _members(part):
            if is_folder or name == _CONTENTS:
                continue
            if expected.pop(name[len(_FILES):], None) != _digest(stream):
                raise ArchiveError("damaged", name)
    except _UNREADABLE as error:
        raise ArchiveError("damaged", str(part)) from error
    if expected:
        raise ArchiveError("damaged", next(iter(expected)))


def _digest(stream) -> str:
    digest = hashlib.sha256()
    while data := stream.read(_CHUNK):
        digest.update(data)
    return digest.hexdigest()


def _extract(path: Path, target: Path) -> None:
    os.makedirs(long_path(target))
    written, listed = {}, None
    for name, stream, is_folder in _members(path):
        if name == _CONTENTS:
            listed = json.loads(stream.read())
            continue
        relative = _checked(name.removeprefix(_FILES))
        if is_folder:
            os.makedirs(long_path(target / relative), exist_ok=True)
            continue
        os.makedirs(long_path((target / relative).parent), exist_ok=True)
        with open(long_path(target / relative), "xb") as output:
            hashed = _Hashed(output)
            shutil.copyfileobj(stream, hashed, _CHUNK)
        written[relative] = hashed.digest.hexdigest()
    if listed is None or written != {name: digest for name, _, _, digest in listed["files"]}:
        raise ArchiveError("damaged", str(path))
    for name, _, modified, _ in listed["files"]:
        os.utime(long_path(target / name), ns=(modified, modified))


def _part(target: Path) -> Path:
    return target.with_name(target.name + ".part")


def _unpacked(target: Path) -> Path:
    return target.with_name(target.name.removesuffix(ARCHIVE_SUFFIX) + ".restoring")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    part = _part(path)
    with open(long_path(part), "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    retried(lambda: os.replace(long_path(part), long_path(path)))


def _unlink(path: Path) -> None:
    try:
        retried(lambda: os.unlink(long_path(path)))
    except FileNotFoundError:
        pass
