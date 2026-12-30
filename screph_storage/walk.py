"""File walks that never leave the tree: no symlinks, no junctions or other reparse points.

Junctions are common in agent scratch folders (a ``workspaces`` link back to the real markup
frames); following one would count those frames twice and could remove them.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import sys
from typing import Iterable, Iterator

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})
SKIPPED_NAMES = frozenset({".git", "node_modules", "__pycache__"})
_REPARSE = 0x400


def long_path(path: str | Path) -> str:
    """The path in the Windows form without the 260 character limit; elsewhere unchanged. Names stay as
    they are: ``abspath`` alone would turn ``a.`` into ``a`` and ``nul`` into a device."""
    text = os.path.normpath(path) if os.path.splitdrive(path)[0] and os.path.isabs(path) else os.path.abspath(path)
    if os.name != "nt" or text.startswith("\\\\?\\"):
        return text
    return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text


def _retry_readonly(action, path: str, error: OSError) -> None:
    info = os.lstat(path)
    if (not isinstance(error, PermissionError) or action not in (os.unlink, os.rmdir)
            or is_link(info) or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)
            or info.st_mode & stat.S_IWRITE):
        raise error
    os.chmod(path, info.st_mode | stat.S_IWRITE)
    action(path)


def remove_path(path: str | Path) -> None:
    """Remove one entry without changing permissions through a link."""
    name = long_path(path)
    info = os.lstat(name)
    if is_link(info):
        raise OSError(f"Refusing to remove a linked root: {path}")
    if stat.S_ISDIR(info.st_mode):
        remove_tree(name)
        return
    try:
        os.unlink(name)
    except PermissionError as error:
        _retry_readonly(os.unlink, name, error)


def remove_tree(folder: str | Path) -> None:
    """Delete a folder with everything in it, read-only files (objects of Git) included. A missing folder is
    fine; one file that cannot be deleted leaves only itself, and its error is raised at the end."""
    errors: list[OSError] = []

    def again(action, path, error) -> None:
        error = error[1] if isinstance(error, tuple) else error
        if isinstance(error, FileNotFoundError):
            return
        try:
            _retry_readonly(action, path, error)
        except OSError as last:
            errors.append(last)

    # ``onexc`` came with Python 3.12, the program that manages its runs may use 3.11.
    shutil.rmtree(long_path(folder), **{"onexc" if sys.version_info >= (3, 12) else "onerror": again})
    if errors:
        raise errors[0]


def is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


def walk_files(root: str | Path, *, skip: Iterable[str | Path] = (), skip_worktrees: bool = False,
               skip_names: frozenset[str] = SKIPPED_NAMES,
               errors: list[str] | None = None) -> Iterator[tuple[Path, os.stat_result]]:
    """(path, lstat) of every regular file below ``root``.

    ``skip``: folders not entered. ``skip_worktrees``: a folder holding ``.git`` (a checkout) is not
    entered. ``errors`` collects folders that could not be listed and entries whose metadata could not
    be read.
    """
    root = Path(root)
    try:
        if is_link(os.lstat(root)):
            return  # a linked root would lead outside the tree
    except FileNotFoundError:
        return
    except OSError:
        if errors is not None:
            errors.append(str(root))
        return
    skipped = {os.path.normcase(str(Path(path).absolute())) for path in skip}
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            entries = list(os.scandir(directory))
        except FileNotFoundError:
            continue
        except OSError:
            if errors is not None:
                errors.append(str(directory))
            continue
        if skip_worktrees and directory != root and any(entry.name == ".git" for entry in entries):
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                if errors is not None:
                    errors.append(entry.path)
                continue
            if is_link(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                if entry.name in skip_names or os.path.normcase(os.path.abspath(entry.path)) in skipped:
                    continue
                pending.append(Path(entry.path))
            elif stat.S_ISREG(info.st_mode):
                yield Path(entry.path), info


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_SUFFIXES


def folder_bytes(folder: str | Path) -> int:
    return sum(info.st_size for _, info in walk_files(folder))
