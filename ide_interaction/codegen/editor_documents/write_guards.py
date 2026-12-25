"""Coordinate local editor state with controlled file tools in this process."""

from contextlib import contextmanager
from functools import wraps
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4
from weakref import WeakKeyDictionary

_lock = RLock()
_dirty_paths = WeakKeyDictionary()
_file_operations: dict[str, tuple[str, ...]] = {}


class EditorFileOperationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _overlaps(first: str, second: str) -> bool:
    return first == second or first.startswith(second + os.sep) or second.startswith(first + os.sep)


def reserve_file_operation(paths, *, reject_dirty: bool = False) -> str:
    """Reserve a subtree without holding the editor lock during slow OS work."""
    keys = tuple(_identity(path) for path in paths)
    with _lock:
        if any(_overlaps(key, active) for key in keys for values in _file_operations.values() for active in values):
            raise EditorFileOperationError("busy", "Another file operation is using this path.")
        if reject_dirty and any(_overlaps(key, dirty) for key in keys for values in _dirty_paths.values() for dirty in values):
            raise EditorFileOperationError("dirty_buffer", "Save or close the modified documents before moving them to trash.")
        token = uuid4().hex
        _file_operations[token] = keys
        return token


def release_file_operation(token: str) -> None:
    with _lock:
        _file_operations.pop(token, None)


def assert_file_operation(token: str, paths) -> None:
    with _lock:
        if _file_operations.get(token) != tuple(_identity(path) for path in paths):
            raise EditorFileOperationError("stale_operation", "The file operation reservation is no longer valid.")


def _identity(path):
    return os.path.normcase(str(Path(path).resolve()))


def publishes_editor_state(method):
    """Publish host-model changes while excluding a concurrent controlled write."""

    @wraps(method)
    def wrapped(store, *args, **kwargs):
        with _lock:
            try:
                return method(store, *args, **kwargs)
            finally:
                _dirty_paths[store] = frozenset(
                    _identity(item.file_path)
                    for item in store.snapshots()
                    if item.file_path and item.dirty
                )

    return wrapped


@contextmanager
def editor_write_guard(path, *, reservation: str | None = None):
    """Expose current local dirty state and hold it through the file mutation.

    External editors and terminal processes do not participate in this guard.
    Their file changes are still checked by the operation's disk baseline.
    """
    with _lock:
        key = _identity(path)
        if reservation is not None and not any(_overlaps(key, active) for active in _file_operations.get(reservation, ())):
            raise EditorFileOperationError("stale_operation", "The document write reservation is no longer valid.")
        if any(_overlaps(key, active) for token, values in _file_operations.items() if token != reservation for active in values):
            raise EditorFileOperationError("busy", "A file operation is in progress; retry after it completes.")
        dirty = any(key in paths for paths in _dirty_paths.values())
        if reservation is None:
            yield dirty
            return
    # The request owns an exclusive path reservation until GUI publication.
    # Disk I/O must not hold the model lock: newer editor text may still arrive.
    yield dirty
