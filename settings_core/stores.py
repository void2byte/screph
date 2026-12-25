"""Settings storage adapters."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, MutableMapping


MISSING = object()


def _file_identity(path: Path) -> tuple[int, int, int, int] | None:
    try:
        item = path.lstat()
    except FileNotFoundError:
        return None
    return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns


class SettingsStoreError(RuntimeError):
    pass


class InMemorySettingsStore:
    def __init__(
        self,
        initial: MutableMapping[str, Any] | None = None,
    ) -> None:
        self.path = ":memory:"
        self._data = copy.deepcopy(dict(initial or {}))

    def load(self) -> dict[str, Any]:
        return copy.deepcopy(self._data)

    def save(self, data: MutableMapping[str, Any]) -> None:
        self._data = copy.deepcopy(dict(data))


class JsonSettingsStore:
    def __init__(self, path: str | Path) -> None:
        self.path = os.fspath(path)

    def load(self) -> dict[str, Any]:
        path = Path(self.path)
        if not path.exists():
            return {}
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            raise SettingsStoreError(
                f"Failed to load settings JSON {path}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise SettingsStoreError(
                f"Settings JSON root must be an object: {path}"
            )
        return data

    def save(self, data: MutableMapping[str, Any]) -> None:
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        created_file_id = None
        source_identity = None
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix=f"{path.stem}_",
                suffix=path.suffix or ".json",
                dir=os.fspath(path.parent),
            )
            created = os.fstat(fd)
            created_file_id = created.st_dev, created.st_ino
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(dict(data), handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            source = Path(temp_path)
            written_identity = _file_identity(source)
            if written_identity is None or written_identity[:2] != created_file_id:
                raise SettingsStoreError(f"Temporary settings JSON changed before replace: {source}")
            source_identity = written_identity
            target_identity = _file_identity(path)
            for attempt in range(11):
                try:
                    os.replace(temp_path, path)
                    break
                except PermissionError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32) or attempt == 10:
                        raise
                    # Windows readers can briefly deny delete sharing. Retry
                    # the same atomic replace only while both names are stable.
                    time.sleep(0.02)
                    if (_file_identity(source) != source_identity
                            or _file_identity(path) != target_identity):
                        raise SettingsStoreError(
                            f"Settings JSON changed during replace retry: {path}"
                        ) from exc
        finally:
            if temp_path and created_file_id is not None:
                try:
                    current = _file_identity(Path(temp_path))
                    owned = current is not None and current[:2] == created_file_id
                    if source_identity is not None:
                        owned = owned and current == source_identity
                    if owned:
                        os.remove(temp_path)
                except OSError:
                    pass


def get_nested(
    data: MutableMapping[str, Any],
    key: str,
    default: Any = MISSING,
) -> Any:
    current: Any = data
    for part in str(key).split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def set_nested(data: MutableMapping[str, Any], key: str, value: Any) -> None:
    current: MutableMapping[str, Any] = data
    parts = str(key).split(".")
    for part in parts[:-1]:
        next_value = current.get(part)
        if not isinstance(next_value, dict):
            next_value = {}
            current[part] = next_value
        current = next_value
    current[parts[-1]] = value


def deep_merge(
    target: MutableMapping[str, Any],
    source: MutableMapping[str, Any],
) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            deep_merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)
