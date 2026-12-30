"""Temporary output on the disk the machine chose: test folders, laboratory workspaces, films.

``StorageSettings.temp_root`` names the folder. Every child of it is one disposable result. The project
that declares the folder as an area of kind ``temp`` deletes whole children, oldest first: those older
than ``scratch_days``, and more of them while the disk has less than ``min_free_gb`` free. A child
changed within the last two hours, holding a ``KEEP`` file or a git checkout stays. Temporary output
does not go through the trash: a move on the same disk would free nothing.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import time

from .declaration import DECLARATION_NAME, ProjectStorage
from .policy import StoragePolicy, StorageSettings, load_settings
from .walk import is_link, remove_path, walk_files

ACTIVE_S = 2 * 3600
KEEP_MARKER = "KEEP"
PYTEST_PREFIX = "pt-"


def temp_folder(name: str, settings: StorageSettings | None = None) -> Path | None:
    """``<temp_root>/<name>``, created; None when no folder is configured or its disk is not writable
    (an external disk can be unplugged), so the caller keeps its usual place."""
    if not re.fullmatch(r"[\w][\w.-]*", name):
        raise ValueError("A temporary folder needs a plain name.")
    settings = load_settings() if settings is None else settings
    if not settings.temp_root:
        return None
    root = Path(settings.temp_root)
    folder = root / name
    try:
        if not root.parent.is_dir():
            return None
        folder.mkdir(parents=True, exist_ok=True)
        if not os.access(folder, os.W_OK):
            return None
    except OSError:
        return None
    return folder


def request_cleanup(settings: StorageSettings | None = None) -> int | None:
    """Start a pass of the project that declares the temporary folder when one is due."""
    from .engine import spawn_if_due

    try:
        settings = load_settings() if settings is None else settings
        if not settings.temp_root:
            return None
        for folder in Path(settings.temp_root).parents:
            if (folder / DECLARATION_NAME).is_file():
                return spawn_if_due(folder, settings=settings)
    except (OSError, ValueError):
        pass
    return None


def pytest_basetemp(checkout: str | Path, requested: str | None = None,
                    settings: StorageSettings | None = None) -> str | None:
    """Where the tests of ``checkout`` write. A folder requested outside the checkout is the caller's
    choice and stays. The checkout's path is part of the name: worktrees never share a folder."""
    checkout = Path(checkout).resolve()
    if requested and not Path(requested).resolve().is_relative_to(checkout):
        return requested
    try:
        settings = load_settings() if settings is None else settings
        label = Path(requested).name if requested else f"run-{os.getpid()}"
        key = hashlib.sha256(os.path.normcase(str(checkout)).encode()).hexdigest()[:6]
        folder = temp_folder(f"{PYTEST_PREFIX}{key}-{re.sub(r'[^A-Za-z0-9_.-]', '_', label)}", settings)
    except (OSError, ValueError):
        return requested
    return requested if folder is None else str(folder)


def evict(project: ProjectStorage, policy: StoragePolicy, *, now: float | None = None,
          free_bytes: int | None = None) -> dict:
    """Delete expired temporary folders, then the oldest ones until ``min_free_gb`` is free."""
    now = time.time() if now is None else now
    result = dict(folders=0, bytes=0, failed=0, issues=[])
    if free_bytes is None:
        try:
            free_bytes = shutil.disk_usage(project.root).free
        except OSError:
            return result
    found = []
    for area in project.areas:
        root = project.area_path(area)
        if area.kind != "temp" or not root.is_dir() or is_link(os.lstat(root)):
            continue
        for entry in os.scandir(root):
            try:
                info = entry.stat(follow_symlinks=False)
                measured = None if is_link(info) else _measure(Path(entry.path), info, now)
            except OSError:
                continue
            if measured is not None:
                found.append(measured)
    need = policy.min_free_gb * 2**30
    for newest, size, path in sorted(found, key=lambda row: row[0]):
        if now - newest < policy.scratch_days * 86400 and free_bytes >= need:
            break
        try:
            if (path / KEEP_MARKER).exists() or _changed(os.lstat(path)) > newest:
                continue
            remove_path(path)
        except OSError as error:
            result["failed"] += 1
            if len(result["issues"]) < 20:
                result["issues"].append(dict(path=str(path), error=str(error)))
            continue
        result["folders"] += 1
        result["bytes"] += size
        free_bytes += size
    return result


def _measure(path: Path, info: os.stat_result, now: float) -> tuple[float, int, Path] | None:
    """(last change, bytes, path), or None for a child that stays."""
    newest, size = _changed(info), info.st_size
    if path.is_dir():
        pytest_output = path.name.startswith(PYTEST_PREFIX)
        if (path / KEEP_MARKER).exists() or (not pytest_output and _has_checkout(path)):
            return None
        size = 0
        errors = []
        # Unlike the image inventory, eviction includes Git objects and test caches.
        for _, data in walk_files(path, skip_names=frozenset(), errors=errors):
            # Tests simulate future mtimes. Keep the actual creation time as evidence of use.
            changed = data.st_ctime if pytest_output and data.st_mtime > now else _changed(data)
            newest, size = max(newest, changed), size + data.st_size
        if errors:
            return None
    if now - newest < ACTIVE_S:
        return None
    return newest, size, path


def _changed(info: os.stat_result) -> float:
    """A copied file keeps its old modification time; on Windows ``st_ctime`` is its creation."""
    return max(info.st_mtime, info.st_ctime)


def _has_checkout(folder: Path) -> bool:
    for directory, names, files in os.walk(folder):
        if ".git" in names or ".git" in files:
            return True
        names[:] = [name for name in names if not is_link(os.lstat(os.path.join(directory, name)))]
    return False
