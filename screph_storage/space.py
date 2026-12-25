"""How much space is left and how much the archives and trashes take: one estimate per machine.

``<machine data folder>/screph_storage/space.json`` keeps the totals every pass, packing and return
reports and the free space of each project's disk with the time it was asked. Whoever needs the numbers
(a window, another Screph, a script launcher) reads this file; the disk is asked again only when the
answer is older than an hour, by one process at a time. No files are walked here: the sizes are as old
as the last pass, which is enough to decide whether to offer a cleanup.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import time

from .declaration import ProjectStorage
from .locks import retried, wait_lock
from .paths import settings_file_path

SPACE_SCHEMA = "screph.storage-space.v1"
MAX_AGE_S = 3600.0
_LOCK_S = 5.0
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SpaceEstimate:
    """``live_bytes`` is None until a pass measured the project. ``trash_bytes`` is the trash of every
    project that reported one, ``project_trash_bytes`` of this project."""
    checked_at: float
    free_bytes: int
    live_bytes: int | None
    archive_bytes: int
    project_trash_bytes: int
    trash_bytes: int


def space_file_path() -> Path:
    return settings_file_path().with_name("space.json")


def report(project: ProjectStorage, *, archive: int, trash: int, live: int | None = None,
           now: float | None = None) -> None:
    """Totals measured by a pass, together with a fresh answer about the free space."""
    def change(row: dict) -> None:
        row.update(archive=int(archive), trash=int(trash))
        if live is not None:
            row["live"] = int(live)
        _ask(row, project, time.time() if now is None else now)

    _update(project, change)


def adjust(project: ProjectStorage, *, live: int = 0, archive: int = 0, trash: int = 0) -> None:
    """One packing, return or deletion between passes. A project no pass has measured stays unknown."""
    if not (live or archive or trash):
        return

    def change(row: dict) -> None:
        for name, delta in dict(live=live, archive=archive, trash=trash).items():
            if name in row:
                row[name] = max(0, row[name] + int(delta))

    _update(project, change, known_only=True)


def saved(project: ProjectStorage) -> SpaceEstimate | None:
    """The last estimate, whatever its age; one small file is read."""
    projects = _read()
    row = projects.get(_key(project))
    return _estimate(row, projects) if row and "free" in row else None


def estimate(project: ProjectStorage, *, now: float | None = None, max_age_s: float = MAX_AGE_S
             ) -> SpaceEstimate | None:
    """The saved estimate while it is younger than ``max_age_s``, whoever made it; otherwise the disk is
    asked once. None when the disk cannot be asked."""
    now = time.time() if now is None else now

    def fresh(row: dict) -> bool:
        return "free" in row and 0 <= now - row["checked_at"] < max_age_s

    projects = _read()
    if not fresh(projects.get(_key(project), {})):
        def change(row: dict) -> bool:
            # Another process may have asked while this one waited for the lock.
            return False if fresh(row) else _ask(row, project, now)

        projects = _update(project, change)
    row = projects.get(_key(project), {})
    return _estimate(row, projects) if "free" in row else None


def reported_roots() -> list[Path]:
    """Folders of the projects whose trash ``trash_bytes`` adds up."""
    return [Path(key) for key in _read()]


def _estimate(row: dict, projects: dict[str, dict]) -> SpaceEstimate:
    return SpaceEstimate(checked_at=row["checked_at"], free_bytes=row["free"], live_bytes=row.get("live"),
                         archive_bytes=row.get("archive", 0), project_trash_bytes=row.get("trash", 0),
                         trash_bytes=sum(item.get("trash", 0) for item in projects.values()))


def _ask(row: dict, project: ProjectStorage, now: float) -> bool:
    try:
        row["free"] = int(shutil.disk_usage(project.root).free)
    except OSError:
        return False
    row["checked_at"] = now
    return True


def _key(project: ProjectStorage) -> str:
    return os.path.normcase(str(Path(project.root).absolute()))


def _read() -> dict[str, dict]:
    """Rows of the projects that still exist: a removed folder has no trash, and the next write drops it."""
    try:
        payload = json.loads(space_file_path().read_text(encoding="utf-8"))
        projects = payload["projects"] if payload.get("schema") == SPACE_SCHEMA else {}
        return {key: row for key, row in projects.items() if isinstance(row, dict) and all(
            type(value) in (int, float) for value in row.values()) and os.path.isdir(key)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}  # an estimate: the next pass writes it anew


def _update(project: ProjectStorage, change, *, known_only: bool = False) -> dict[str, dict]:
    """Read, change this project's row and publish the file under one lock. Housekeeping: a locked or
    unwritable file is logged and never stops a pass."""
    path = space_file_path()
    if known_only and _key(project) not in (projects := _read()):
        return projects
    try:
        stream = wait_lock(path.with_name("space.lock"), _LOCK_S)
        if stream is None:
            logger.warning("space estimate is busy: %s", path)
            return _read()
        try:
            projects = _read()
            row = dict(projects.get(_key(project), {}))
            if change(row) is False:
                return projects
            projects[_key(project)] = row
            handle, temporary = tempfile.mkstemp(prefix=".space-", suffix=".json", dir=path.parent)
            with os.fdopen(handle, "w", encoding="utf-8") as output:
                json.dump(dict(schema=SPACE_SCHEMA, projects=projects), output, ensure_ascii=False, indent=1)
            retried(lambda: os.replace(temporary, path))
            return projects
        finally:
            stream.close()
    except OSError:
        logger.warning("space estimate is not saved: %s", path, exc_info=True)
        return _read()
