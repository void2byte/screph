"""Qt-free polygon and brush conversion into canonical instance masks."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from itertools import chain
import math

from .instance_mask import BinaryInstanceMask, require_mask_dimensions

_EPSILON = 1e-7
Point = tuple[float, float]


def rasterize_simple_polygon(
    *,
    width: int,
    height: int,
    points: Sequence[tuple[object, object]],
) -> BinaryInstanceMask:
    """Fill pixels whose centers are inside one validated simple polygon."""

    require_mask_dimensions(width, height)
    ring = _validated_ring(points, width=width, height=height)
    min_y = max(0, math.floor(min(point[1] for point in ring)))
    max_y = min(height, math.ceil(max(point[1] for point in ring)))
    foreground: list[range] = []
    edges = tuple(zip(ring, ring[1:] + ring[:1]))
    for y in range(min_y, max_y):
        scan_y = y + 0.5
        crossings: list[float] = []
        for (x1, y1), (x2, y2) in edges:
            if abs(y2 - y1) <= _EPSILON:
                continue
            if (y1 <= scan_y < y2) or (y2 <= scan_y < y1):
                crossings.append(x1 + (scan_y - y1) * (x2 - x1) / (y2 - y1))
        crossings.sort()
        if len(crossings) % 2:
            raise ValueError("polygon scanline has an unmatched boundary")
        for left, right in zip(crossings[0::2], crossings[1::2]):
            start_x = max(0, math.ceil(left - 0.5))
            end_x = min(width, math.ceil(right - 0.5))
            if start_x < end_x:
                foreground.append(range(y * width + start_x, y * width + end_x))
    if not foreground:
        raise ValueError("polygon does not cover any source pixels")
    return BinaryInstanceMask.from_foreground_indices(
        width=width,
        height=height,
        indices=chain.from_iterable(foreground),
    )


def brush_disk_indices(
    *,
    width: int,
    height: int,
    center: tuple[object, object],
    radius: object,
) -> tuple[int, ...]:
    """Return source pixels covered by a circular brush at one position."""

    require_mask_dimensions(width, height)
    center_x = _finite(center[0], "brush center x")
    center_y = _finite(center[1], "brush center y")
    resolved_radius = _finite(radius, "brush radius")
    if resolved_radius <= 0.0:
        raise ValueError("brush radius must be positive")
    left = max(0, math.floor(center_x - resolved_radius))
    right = min(width, math.ceil(center_x + resolved_radius))
    top = max(0, math.floor(center_y - resolved_radius))
    bottom = min(height, math.ceil(center_y + resolved_radius))
    squared_radius = resolved_radius * resolved_radius
    return tuple(
        y * width + x
        for y in range(top, bottom)
        for x in range(left, right)
        if (x + 0.5 - center_x) ** 2 + (y + 0.5 - center_y) ** 2
        <= squared_radius + _EPSILON
    )


def edit_instance_mask(
    mask: BinaryInstanceMask | None,
    *,
    width: int,
    height: int,
    pixel_indices: Iterable[int],
    foreground: bool,
) -> BinaryInstanceMask | None:
    """Apply one brush transaction; ``None`` represents no remaining object."""

    require_mask_dimensions(width, height)
    if type(foreground) is not bool:
        raise TypeError("foreground must be a boolean")
    if mask is not None:
        if not isinstance(mask, BinaryInstanceMask):
            raise TypeError("mask must be BinaryInstanceMask or None")
        if mask.width != width or mask.height != height:
            raise ValueError("mask dimensions do not match the edit surface")
        packed = bytearray(mask.packed_bits)
    else:
        packed = bytearray((width * height + 7) // 8)
    for index in pixel_indices:
        if isinstance(index, bool) or not isinstance(index, int):
            raise TypeError("brush pixel indices must be integers")
        if not 0 <= index < width * height:
            raise ValueError("brush pixel index is outside the edit surface")
        bit = 1 << (index % 8)
        if foreground:
            packed[index // 8] |= bit
        else:
            packed[index // 8] &= ~bit
    if not any(packed):
        return None
    return BinaryInstanceMask(width=width, height=height, packed_bits=bytes(packed))


def _validated_ring(
    points: Sequence[tuple[object, object]],
    *,
    width: int,
    height: int,
) -> tuple[Point, ...]:
    ring = tuple(
        (_finite(point[0], "polygon x"), _finite(point[1], "polygon y"))
        for point in points
    )
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("polygon requires at least three points")
    if len(set(ring)) != len(ring):
        raise ValueError("polygon points must be unique")
    if any(not 0.0 <= x <= width or not 0.0 <= y <= height for x, y in ring):
        raise ValueError("polygon point is outside the source image")
    if _self_intersects(ring):
        raise ValueError("polygon boundary intersects itself")
    if abs(_signed_area(ring)) <= _EPSILON:
        raise ValueError("polygon must have non-zero area")
    return ring


def _self_intersects(points: Sequence[Point]) -> bool:
    segments = tuple(zip(points, points[1:] + points[:1]))
    for first_index, first in enumerate(segments):
        for second_index in range(first_index + 1, len(segments)):
            if second_index == first_index + 1:
                continue
            if first_index == 0 and second_index == len(segments) - 1:
                continue
            if _segments_intersect(first[0], first[1], *segments[second_index]):
                return True
    return False


def _segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    orientations = (
        _orientation(a, b, c),
        _orientation(a, b, d),
        _orientation(c, d, a),
        _orientation(c, d, b),
    )
    if _opposite_signs(orientations[0], orientations[1]) and _opposite_signs(
        orientations[2], orientations[3]
    ):
        return True
    for orientation, point, start, end in (
        (orientations[0], c, a, b),
        (orientations[1], d, a, b),
        (orientations[2], a, c, d),
        (orientations[3], b, c, d),
    ):
        if abs(orientation) <= _EPSILON and _point_on_segment(point, start, end):
            return True
    return False


def _opposite_signs(first: float, second: float) -> bool:
    return (first > _EPSILON and second < -_EPSILON) or (
        first < -_EPSILON and second > _EPSILON
    )


def _orientation(first: Point, second: Point, third: Point) -> float:
    return (second[0] - first[0]) * (third[1] - first[1]) - (second[1] - first[1]) * (
        third[0] - first[0]
    )


def _point_on_segment(point: Point, start: Point, end: Point) -> bool:
    return (
        min(start[0], end[0]) - _EPSILON <= point[0] <= max(start[0], end[0]) + _EPSILON
        and min(start[1], end[1]) - _EPSILON
        <= point[1]
        <= max(start[1], end[1]) + _EPSILON
    )


def _signed_area(points: Sequence[Point]) -> float:
    return (
        sum(
            start[0] * end[1] - end[0] * start[1]
            for start, end in zip(points, points[1:] + points[:1])
        )
        / 2.0
    )


def _finite(value: object, field_name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{field_name} must be numeric")
    resolved = float(value)
    if not math.isfinite(resolved):
        raise ValueError(f"{field_name} must be finite")
    return resolved


__all__ = [
    "brush_disk_indices",
    "edit_instance_mask",
    "rasterize_simple_polygon",
]
