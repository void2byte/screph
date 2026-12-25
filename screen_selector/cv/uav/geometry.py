from __future__ import annotations

from typing import Any, Mapping


def normalized_bounds(value: object) -> dict[str, float]:
    if not isinstance(value, Mapping):
        return {}
    try:
        bounds = {
            "x": float(value.get("x", 0.0)),
            "y": float(value.get("y", 0.0)),
            "width": float(value.get("width", 0.0)),
            "height": float(value.get("height", 0.0)),
        }
    except (TypeError, ValueError):
        return {}
    if bounds["width"] <= 0 or bounds["height"] <= 0:
        return {}
    return bounds


def to_mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}
