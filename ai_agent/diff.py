"""Deterministic, serializable structural diffs for agent actions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Any, Mapping, TypeAlias


DiffPathPart: TypeAlias = str | int
DiffPath: TypeAlias = tuple[DiffPathPart, ...]
JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]


class DiffKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"
    TYPE_CHANGED = "type_changed"


@dataclass(frozen=True)
class DiffEntry:
    """One leaf or branch change in a structural diff."""

    path: DiffPath
    kind: DiffKind
    before: JsonValue | None = None
    after: JsonValue | None = None
    has_before: bool = True
    has_after: bool = True

    def to_dict(self) -> dict[str, JsonValue]:
        payload: dict[str, JsonValue] = {
            "path": list(self.path),
            "pointer": format_diff_pointer(self.path),
            "kind": self.kind.value,
            "has_before": self.has_before,
            "has_after": self.has_after,
        }
        if self.has_before:
            payload["before"] = self.before
        if self.has_after:
            payload["after"] = self.after
        return payload


@dataclass(frozen=True)
class AgentDiff:
    """Serializable result of comparing two JSON-like values."""

    entries: tuple[DiffEntry, ...]

    @property
    def changed(self) -> bool:
        return bool(self.entries)

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "changed": self.changed,
            "change_count": len(self.entries),
            "entries": [entry.to_dict() for entry in self.entries],
        }


def build_agent_diff(before: object, after: object) -> AgentDiff:
    """Compare two JSON-like roots and return a deterministic structural diff.

    Supported roots are mappings with string keys, lists, and JSON scalar
    values. Unsupported values fail explicitly instead of being stringified.
    """

    normalized_before = _normalize(before, path=())
    normalized_after = _normalize(after, path=())
    entries: list[DiffEntry] = []
    _compare(normalized_before, normalized_after, path=(), entries=entries)
    return AgentDiff(entries=tuple(entries))


def format_diff_pointer(path: DiffPath) -> str:
    """Return an RFC 6901-style pointer for a diff path."""

    if not path:
        return ""
    escaped = (
        str(part).replace("~", "~0").replace("/", "~1")
        for part in path
    )
    return "/" + "/".join(escaped)


def _normalize(value: object, *, path: DiffPath) -> JsonValue:
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(
                f"Agent diff does not support non-finite numbers at "
                f"{format_diff_pointer(path) or '<root>'}"
            )
        return value
    if isinstance(value, Mapping):
        normalized: dict[str, JsonValue] = {}
        for key in sorted(value, key=_mapping_sort_key):
            if not isinstance(key, str):
                raise TypeError(
                    f"Agent diff mapping keys must be strings at "
                    f"{format_diff_pointer(path) or '<root>'}; "
                    f"got {type(key).__name__}"
                )
            normalized[key] = _normalize(value[key], path=(*path, key))
        return normalized
    if isinstance(value, list):
        return [
            _normalize(item, path=(*path, index))
            for index, item in enumerate(value)
        ]
    raise TypeError(
        f"Agent diff does not support {type(value).__name__} at "
        f"{format_diff_pointer(path) or '<root>'}"
    )


def _mapping_sort_key(key: object) -> tuple[str, str]:
    return type(key).__name__, repr(key)


def _compare(
    before: JsonValue,
    after: JsonValue,
    *,
    path: DiffPath,
    entries: list[DiffEntry],
) -> None:
    if type(before) is not type(after):
        entries.append(
            DiffEntry(
                path=path,
                kind=DiffKind.TYPE_CHANGED,
                before=before,
                after=after,
            )
        )
        return

    if isinstance(before, dict) and isinstance(after, dict):
        before_keys = set(before)
        after_keys = set(after)
        for key in sorted(before_keys | after_keys):
            child_path = (*path, key)
            if key not in before:
                entries.append(
                    DiffEntry(
                        path=child_path,
                        kind=DiffKind.ADDED,
                        after=after[key],
                        has_before=False,
                    )
                )
            elif key not in after:
                entries.append(
                    DiffEntry(
                        path=child_path,
                        kind=DiffKind.REMOVED,
                        before=before[key],
                        has_after=False,
                    )
                )
            else:
                _compare(
                    before[key],
                    after[key],
                    path=child_path,
                    entries=entries,
                )
        return

    if isinstance(before, list) and isinstance(after, list):
        shared_length = min(len(before), len(after))
        for index in range(shared_length):
            _compare(
                before[index],
                after[index],
                path=(*path, index),
                entries=entries,
            )
        for index in range(shared_length, len(before)):
            entries.append(
                DiffEntry(
                    path=(*path, index),
                    kind=DiffKind.REMOVED,
                    before=before[index],
                    has_after=False,
                )
            )
        for index in range(shared_length, len(after)):
            entries.append(
                DiffEntry(
                    path=(*path, index),
                    kind=DiffKind.ADDED,
                    after=after[index],
                    has_before=False,
                )
            )
        return

    if before != after:
        entries.append(
            DiffEntry(
                path=path,
                kind=DiffKind.CHANGED,
                before=before,
                after=after,
            )
        )
