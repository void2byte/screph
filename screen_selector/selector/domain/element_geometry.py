"""Normalize interactive point sequences before they become Geometry V1."""

from __future__ import annotations

from collections.abc import Sequence


POINT_GEOMETRY_TYPES = frozenset({"polygon", "path", "lasso"})


def normalize_element_geometry_data(
    geometry_type: object,
    geometry_data: object,
) -> object:
    """Return a validated runtime point sequence for interactive geometry."""

    kind = str(geometry_type or "rect").strip().lower()
    if kind not in POINT_GEOMETRY_TYPES or geometry_data is None:
        return geometry_data

    raw_points = geometry_data
    if not isinstance(raw_points, Sequence) or isinstance(
        raw_points,
        (str, bytes, bytearray),
    ):
        raise ValueError(f"{kind} geometry_data must contain a point sequence")

    return [_normalize_point(point, index=index) for index, point in enumerate(raw_points)]


def _normalize_point(point: object, *, index: int) -> list[float]:
    if isinstance(point, Sequence) and not isinstance(
        point,
        (str, bytes, bytearray),
    ):
        if len(point) != 2:
            raise ValueError(f"geometry point {index} must contain exactly two values")
        raw_x, raw_y = point
    else:
        x_getter = getattr(point, "x", None)
        y_getter = getattr(point, "y", None)
        if not callable(x_getter) or not callable(y_getter):
            raise ValueError(f"geometry point {index} must be a coordinate pair")
        raw_x, raw_y = x_getter(), y_getter()

    if isinstance(raw_x, bool) or isinstance(raw_y, bool):
        raise ValueError(f"geometry point {index} coordinates must be numeric")
    try:
        x = float(raw_x)
        y = float(raw_y)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"geometry point {index} coordinates must be numeric"
        ) from exc
    return [x, y]


__all__ = ["POINT_GEOMETRY_TYPES", "normalize_element_geometry_data"]
