"""Finite scalar evidence using the same values as Sequence presentations."""

from __future__ import annotations

import math
from collections.abc import Mapping

from screen_selector.cv.temporal.output_schema import TemporalOutputField, TemporalValueKind


def typed_temporal_output_value(field: TemporalOutputField, value: object) -> object:
    if field.value_kind is TemporalValueKind.FLOAT:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("Expected float-compatible value.")
        normalized = float(value)
        if not math.isfinite(normalized):
            raise ValueError("Expected finite float.")
        return normalized
    if field.value_kind is TemporalValueKind.INTEGER:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError("Expected integer value.")
        return int(value)
    if field.value_kind is TemporalValueKind.BOOLEAN:
        if not isinstance(value, bool):
            raise TypeError("Expected boolean value.")
        return bool(value)
    if field.value_kind is TemporalValueKind.TEXT:
        if not isinstance(value, str):
            raise TypeError("Expected text value.")
        return value
    raise TypeError("Unsupported temporal output value kind.")


def temporal_payload_value(payload: Mapping, path: str) -> tuple[object, bool]:
    current: object = payload
    for segment in path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return None, False
        current = current[segment]
    return current, True
