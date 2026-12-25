"""Guarded text-file I/O, independent of editor models and Qt widgets."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile
import time

from .document_store import DocumentConflictError
from .write_guards import editor_write_guard


class EditorFilePublicationError(OSError):
    """The target was committed; subsequent staging cleanup did not complete."""

    def __init__(self, target: Path, error: Exception):
        self.target = target
        self.cleanup_error = str(error)
        super().__init__(f"File was saved, but staging cleanup failed: {error}")


def read_editor_file(path: Path | str) -> str:
    target = Path(path)
    try:
        return target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return target.read_text(encoding="cp1251")


def atomic_write_editor_file(path: Path | str, text: str, *, reservation=None, exclusive=False, before_publish=None) -> Path:
    with editor_write_guard(path, reservation=reservation):
        return _atomic_write_editor_file(path, text, exclusive=exclusive, before_publish=before_publish)


def _path_identity(path: Path):
    try:
        item = path.lstat()
    except FileNotFoundError:
        return None
    return item.st_dev, item.st_ino, item.st_mode, item.st_size, item.st_mtime_ns, item.st_ctime_ns


def _directory_identity(path: Path):
    item = path.lstat()
    return item.st_dev, item.st_ino, stat.S_IFMT(item.st_mode)


def _created_file_still_at(path: Path, identity) -> bool:
    try:
        item = path.lstat()
    except FileNotFoundError:
        return False
    return (item.st_dev, item.st_ino, stat.S_IFMT(item.st_mode)) == identity


def _replace_staged_file(temporary: Path, target: Path, before_publish, *, created_identity) -> None:
    """Retry a transient Windows sharing denial without changing the save target."""
    parent = target.parent
    parent_identity = _directory_identity(parent)
    parent_resolved = parent.resolve(strict=True)
    source_identity = _path_identity(temporary)
    target_identity = _path_identity(target)
    for attempt in range(11):
        if before_publish is not None:
            before_publish()
        if (parent_identity != _directory_identity(parent)
                or parent_resolved != parent.resolve(strict=True)
                or not _created_file_still_at(temporary, created_identity)
                or source_identity != _path_identity(temporary)
                or target_identity != _path_identity(target)):
            raise DocumentConflictError(
                "The destination or staged file changed during save. Retry after reviewing it."
            )
        try:
            os.replace(temporary, target)
            return
        except PermissionError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32) or attempt == 10:
                raise
            time.sleep(0.02)


def _atomic_write_editor_file(path: Path | str, text: str, *, exclusive=False, before_publish=None) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_text = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    temporary = Path(temporary_text)
    created = os.fstat(fd)
    created_identity = created.st_dev, created.st_ino, stat.S_IFMT(created.st_mode)
    published = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(str(text or ""))
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            if before_publish is not None:
                before_publish()
            if not _created_file_still_at(temporary, created_identity):
                raise DocumentConflictError("The staged file changed before save publication.")
            os.link(temporary, target)
        else:
            _replace_staged_file(temporary, target, before_publish, created_identity=created_identity)
        published = True
    finally:
        try:
            if _created_file_still_at(temporary, created_identity):
                temporary.unlink(missing_ok=True)
        except Exception as exc:
            if published:
                raise EditorFilePublicationError(target, exc) from exc
            raise
    return target
