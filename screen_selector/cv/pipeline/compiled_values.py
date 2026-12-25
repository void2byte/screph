from __future__ import annotations

from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping


def freeze_compiled_value(value: Any) -> Any:
    """Freeze a JSON-compatible value for an in-memory compiled plan."""

    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): freeze_compiled_value(item)
                for key, item in sorted(
                    value.items(),
                    key=lambda entry: str(entry[0]),
                )
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(freeze_compiled_value(item) for item in value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError(
        "Compiled CV operation values must be JSON-compatible; "
        f"got {type(value).__name__}."
    )


def materialize_compiled_value(value: Any) -> Any:
    """Return a mutable plain value suitable for method invocation or JSON."""

    if isinstance(value, Mapping):
        return {
            str(key): materialize_compiled_value(item)
            for key, item in sorted(
                value.items(),
                key=lambda entry: str(entry[0]),
            )
        }
    if isinstance(value, tuple):
        return [materialize_compiled_value(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    return value
