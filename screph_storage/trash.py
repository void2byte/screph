"""The project's own trash: ``<state_dir>/trash/<UTC time>/<path below the project>``.

Nothing is deleted at once: a file is moved here (a rename on the same volume, no
copy) and the whole batch is emptied after ``trash_days``. This is not the Windows Recycle Bin. A
compressed frame's original PNG waits here too, and a whole folder whose content went to the archive;
``restore`` moves them back and removes the JPEG or the archive that replaced them.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import time

from . import space
from .declaration import ProjectStorage
from .policy import StoragePolicy
from .walk import folder_bytes, long_path, remove_tree

BATCH_FORMAT = "%Y%m%dT%H%M%SZ"
MANIFEST = "manifest.jsonl"


def trash_root(project: ProjectStorage) -> Path:
    return project.state_path / "trash"


class TrashBatch:
    def __init__(self, project: ProjectStorage, now: float | None = None) -> None:
        self.project, self.root = project, project.root
        stamp = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc).strftime(BATCH_FORMAT)
        self.directory = trash_root(project) / stamp
        self._manifest = None

    def put(self, path: Path, *, action: str, replacement: Path | None = None, size: int | None = None) -> Path:
        """Move a file, or a folder of ``size`` bytes, here and return its new place."""
        relative = Path(path).relative_to(self.root)
        target = self.directory / relative
        size = os.lstat(path).st_size if size is None else size
        if os.path.isdir(target):
            # This pass moved single files of the folder here before the folder itself.
            target = target.with_name(target.name + ".folder")
        os.makedirs(long_path(target.parent), exist_ok=True)
        if self._manifest is None:
            self._manifest = (self.directory / MANIFEST).open("a", encoding="utf-8")
        # First the row, then the move: a row without its file is harmless, a file without a row is lost. The
        # line break goes first, so that a row the full disk cut short cannot spoil the next one.
        self._manifest.write("\n" + json.dumps(dict(
            path=relative.as_posix(), stored=target.relative_to(self.directory).as_posix(), action=action, bytes=size,
            replacement=Path(replacement).relative_to(self.root).as_posix() if replacement else None)))
        self._manifest.flush()
        os.replace(long_path(path), long_path(target))
        return target

    def close(self) -> None:
        if self._manifest is not None:
            self._manifest.close()
            self._manifest = None


def batches(project: ProjectStorage) -> list[tuple[Path, float]]:
    """(batch folder, its UTC time as epoch), oldest first; other folders are ignored."""
    root = trash_root(project)
    found = []
    if root.is_dir():
        for folder in root.iterdir():
            try:
                stamp = datetime.strptime(folder.name, BATCH_FORMAT).replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                continue
            if folder.is_dir() and not folder.is_symlink():
                found.append((folder, stamp))
    return sorted(found, key=lambda row: row[1])


def _rows(folder: Path) -> list[dict]:
    """One row for each stored file or folder; a repeated move wrote its row again."""
    try:
        lines = (folder / MANIFEST).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    rows = {}
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # the pass was interrupted while it wrote the last line
        row = {"stored": row["path"], "bytes": 0, **row}
        rows[row["stored"]] = row
    return list(rows.values())


def _present(folder: Path) -> list[dict]:
    return [row for row in _rows(folder) if os.path.lexists(long_path(folder / row["stored"]))]


def recorded_bytes(project: ProjectStorage) -> int:
    """Size of the trash by its own manifests: moved folders are not walked."""
    return sum(row["bytes"] for folder, _ in batches(project) for row in _present(folder))


def discard(project: ProjectStorage, relative: str) -> int:
    """Remove for good what the trash keeps of one folder; the bytes removed. An explicit deletion of the
    folder must not leave its copy here."""
    removed = 0
    for folder, _ in batches(project):
        for row in _present(folder):
            if row["path"] == relative or row["path"].startswith(relative + "/"):
                _remove(folder / row["stored"])
                removed += row["bytes"]
    return removed


def _remove(path: Path) -> None:
    if os.path.isdir(long_path(path)):
        remove_tree(path)
        return
    try:
        os.unlink(long_path(path))
    except PermissionError:
        os.chmod(long_path(path), stat.S_IWRITE)
        os.unlink(long_path(path))


def describe(project: ProjectStorage, now: float | None = None, *, only: str | None = None) -> list[dict]:
    now = time.time() if now is None else now
    return [dict(batch=folder.name, moved_at=stamp, age_days=round((now - stamp) / 86400, 2),
                 files=len(_present(folder)), bytes=folder_bytes(folder))
            for folder, stamp in batches(project) if only is None or folder.name == only]


def purge(project: ProjectStorage, policy: StoragePolicy, *, now: float | None = None,
          free_bytes: int | None = None, only: str | None = None) -> dict:
    """Empty batches older than ``trash_days``; while the disk has less than ``min_free_gb`` free, also
    batches older than ``trash_min_days``, oldest first. ``only``: empty that batch now (the user's
    explicit purge), whatever its age. A batch stays, with the reason in ``issues``, while it holds the
    originals of an archive that is damaged or gone, or a file that cannot be deleted."""
    from .archive import unreliable_archive  # archive.py is built on this module

    now = time.time() if now is None else now
    if free_bytes is None:
        try:
            free_bytes = shutil.disk_usage(project.root).free
        except OSError:
            free_bytes = None
    result = dict(purged_batches=[], purged_bytes=0, early=0, issues=[])
    forgotten = 0
    for folder, stamp in batches(project):
        age_days = (now - stamp) / 86400
        if only is not None:
            chosen = folder.name == only
        else:
            expired = age_days >= policy.trash_days
            pressed = (free_bytes is not None and age_days >= policy.trash_min_days
                       and free_bytes < policy.min_free_gb * 2**30)
            chosen = expired or pressed
        if not chosen:
            continue
        rows = _present(folder)
        needed = [dict(path=row["path"], error=reason) for row in rows if row["action"] == "archive"
                  and (reason := unreliable_archive(project, row["path"], folder.name))]
        if needed:
            result["issues"] += needed
            continue
        size = folder_bytes(folder)
        try:
            # The manifest goes last: what could not be deleted stays known.
            for name in sorted(os.listdir(long_path(folder)), key=lambda name: name == MANIFEST):
                _remove(folder / name)
            os.rmdir(long_path(folder))
        except OSError as error:
            result["issues"].append(dict(path=str(folder), error=str(error)))
            continue
        forgotten += sum(row["bytes"] for row in rows)
        result["purged_batches"].append(folder.name)
        result["purged_bytes"] += size
        result["early"] += int(only is None and age_days < policy.trash_days)
        if free_bytes is not None:
            free_bytes += size
    space.adjust(project, trash=-forgotten)
    return result


def restore(project: ProjectStorage, *, batch: str | None = None, match: str | None = None) -> dict:
    """Move trashed files and folders back; what replaced them (a JPEG, an archive) is removed. A file whose
    folder is in the archive now is a conflict: a folder made for it would stand in the archive's way."""
    from .archive import inside_archived, reclaim  # archive.py is built on this module

    result = dict(restored=0, conflicts=0, missing=0)
    live = trashed = 0
    rows = [(folder, row) for folder, _ in batches(project) if batch is None or folder.name == batch
            for row in _rows(folder) if match is None or match.casefold() in row["path"].casefold()]
    # Whole folders first: a frame returned before them would take their place.
    for folder, row in sorted(rows, key=lambda item: item[1]["action"] != "archive"):
        source, target = long_path(folder / row["stored"]), long_path(project.root / row["path"])
        if not os.path.lexists(source):
            result["missing"] += 1
            continue
        if os.path.lexists(target) or inside_archived(project, row["path"]):
            result["conflicts"] += 1
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if row["action"] == "archive":
            if not reclaim(project, row["path"], folder.name, lambda: os.replace(source, target), row["bytes"]):
                result["conflicts"] += 1
                continue
        else:
            os.replace(source, target)
            replaced = 0
            if row.get("replacement"):
                replacement = project.root / row["replacement"]
                replaced = replacement.stat().st_size if replacement.exists() else 0
                replacement.unlink(missing_ok=True)
            live += row["bytes"] - replaced
            trashed += row["bytes"]
        result["restored"] += 1
    space.adjust(project, live=live, trash=-trashed)
    return result
