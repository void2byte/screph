"""Qt-free source-image geometry shared by Selector and Learning."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence


_EPSILON = 1e-7


def _finite(value: object, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be numeric")
    resolved = float(value)
    if not math.isfinite(resolved):
        raise ValueError(f"{name} must be finite")
    return resolved


def _json_number(value: float) -> int | float:
    return int(value) if value.is_integer() else value


@dataclass(frozen=True, slots=True)
class GeometryBounds:
    """Normalized axis-aligned bounds in an explicit owner-defined space."""

    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self) -> None:
        left, top, right, bottom = tuple(
            _finite(value, "bounds") for value in self.as_tuple()
        )
        if right < left or bottom < top:
            raise ValueError("Geometry bounds must be normalized.")
        object.__setattr__(self, "left", left)
        object.__setattr__(self, "top", top)
        object.__setattr__(self, "right", right)
        object.__setattr__(self, "bottom", bottom)

    @classmethod
    def from_xywh(
        cls,
        x: object,
        y: object,
        w: object,
        h: object,
    ) -> "GeometryBounds":
        left = _finite(x, "bbox.x")
        top = _finite(y, "bbox.y")
        width = _finite(w, "bbox.w")
        height = _finite(h, "bbox.h")
        if width < 0 or height < 0:
            raise ValueError("Geometry bbox width and height must be non-negative.")
        return cls(left, top, left + width, top + height)

    @classmethod
    def from_points(
        cls,
        points: Sequence[tuple[float, float]],
    ) -> "GeometryBounds":
        if not points:
            raise ValueError("Cannot compute bounds for an empty point sequence.")
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        return cls(min(xs), min(ys), max(xs), max(ys))

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[float, float]:
        return (self.left + self.width / 2.0, self.top + self.height / 2.0)

    def contains_point(self, point: tuple[float, float]) -> bool:
        x, y = point
        return (
            self.left - _EPSILON <= x <= self.right + _EPSILON
            and self.top - _EPSILON <= y <= self.bottom + _EPSILON
        )

    def contains(self, other: "GeometryBounds") -> bool:
        return (
            self.left <= other.left + _EPSILON
            and self.top <= other.top + _EPSILON
            and self.right + _EPSILON >= other.right
            and self.bottom + _EPSILON >= other.bottom
        )

    def intersects(self, other: "GeometryBounds") -> bool:
        return not (
            other.right < self.left - _EPSILON
            or other.left > self.right + _EPSILON
            or other.bottom < self.top - _EPSILON
            or other.top > self.bottom + _EPSILON
        )

    def as_tuple(self) -> tuple[float, float, float, float]:
        return self.left, self.top, self.right, self.bottom

    def to_bbox_payload(self) -> dict[str, int | float]:
        return {
            "x": _json_number(self.left),
            "y": _json_number(self.top),
            "w": _json_number(self.width),
            "h": _json_number(self.height),
        }


__all__ = ["GeometryBounds"]
