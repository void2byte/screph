"""Owned, deeply immutable JSON values for neutral runtime contracts."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any


def valid_code(code: object) -> bool:
    """Bounded reason for application status, source failures, receipts and notices."""
    return isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9._]{0,95}", code) is not None


def _copy_value(
    value: object,
    field_name: str,
    *,
    frozen: bool,
    error_type: type[Exception],
    depth: int = 0,
) -> Any:
    if depth > 16:
        raise error_type(f"{field_name} exceeds the nesting limit")
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise error_type(
            f"{field_name} must not contain binary payloads; publish a payload ref"
        )
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise error_type(f"{field_name} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise error_type(f"{field_name} keys must be strings")
        result = {
            key: _copy_value(
                item, f"{field_name}.{key}", frozen=frozen,
                error_type=error_type, depth=depth + 1,
            )
            for key, item in value.items()
        }
        return MappingProxyType(result) if frozen else result
    if isinstance(value, (list, tuple)):
        items = (
            _copy_value(
                item, f"{field_name}[{index}]", frozen=frozen,
                error_type=error_type, depth=depth + 1,
            )
            for index, item in enumerate(value)
        )
        return tuple(items) if frozen else list(items)
    raise error_type(f"{field_name} contains unsupported {type(value).__name__}")


def freeze_portable_mapping(
    value: Mapping[str, Any],
    field_name: str,
    *,
    error_type: type[Exception] = ValueError,
) -> Mapping[str, Any]:
    """Copy portable values while preserving the calling owner's error type."""
    if not isinstance(value, Mapping):
        raise error_type(f"{field_name} must be a mapping")
    return _copy_value(value, field_name, frozen=True, error_type=error_type)


def portable_to_document(value: object, field_name: str = "value") -> Any:
    """Return independent JSON-native dict/list values for persistence or IPC."""
    return _copy_value(value, field_name, frozen=False, error_type=ValueError)
