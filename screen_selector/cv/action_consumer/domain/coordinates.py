"""Explicit coordinate-space primitives for action-driven CV artifacts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Literal

CoordinateSpace = Literal["screen_px", "capture_frame_px", "roi_px", "element_px"]

SCREEN_PX: CoordinateSpace = "screen_px"
CAPTURE_FRAME_PX: CoordinateSpace = "capture_frame_px"
ROI_PX: CoordinateSpace = "roi_px"
ELEMENT_PX: CoordinateSpace = "element_px"

_VALID_SPACES = {SCREEN_PX, CAPTURE_FRAME_PX, ROI_PX, ELEMENT_PX}


def _space(value: Any, *, default: CoordinateSpace = SCREEN_PX) -> CoordinateSpace:
    space = str(value or default)
    if space not in _VALID_SPACES:
        raise ValueError(f"Unknown coordinate space: {space}")
    return space  # type: ignore[return-value]


@dataclass(frozen=True)
class Point:
    """A point bound to a named coordinate space."""

    x: float
    y: float
    space: CoordinateSpace = SCREEN_PX

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Point":
        return cls(
            x=float(payload.get("x", 0)),
            y=float(payload.get("y", 0)),
            space=_space(payload.get("space"), default=SCREEN_PX),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "space": self.space}

    def rounded(self) -> "Point":
        return Point(round(self.x), round(self.y), self.space)


@dataclass(frozen=True)
class Rect:
    """A rectangle bound to a named coordinate space."""

    x: float
    y: float
    width: float
    height: float
    space: CoordinateSpace = SCREEN_PX

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Rect":
        width = payload.get("width", payload.get("w", 0))
        height = payload.get("height", payload.get("h", 0))
        return cls(
            x=float(payload.get("x", 0)),
            y=float(payload.get("y", 0)),
            width=float(width or 0),
            height=float(height or 0),
            space=_space(payload.get("space"), default=SCREEN_PX),
        )

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def contains(self, point: Point) -> bool:
        if point.space != self.space:
            raise ValueError(
                f"Point space {point.space!r} does not match rect space {self.space!r}"
            )
        return self.x <= point.x <= self.right and self.y <= point.y <= self.bottom

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "space": self.space,
        }


@dataclass(frozen=True)
class CoordinateTransform:
    """A simple affine transform between two named coordinate spaces."""

    transform_id: str
    from_space: CoordinateSpace
    to_space: CoordinateSpace
    scale_x: float = 1.0
    scale_y: float = 1.0
    offset_x: float = 0.0
    offset_y: float = 0.0

    @classmethod
    def identity(
        cls,
        space: CoordinateSpace,
        *,
        transform_id: str | None = None,
    ) -> "CoordinateTransform":
        return cls(
            transform_id=transform_id or f"{space}_identity",
            from_space=space,
            to_space=space,
        )

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CoordinateTransform":
        return cls(
            transform_id=str(payload.get("id") or payload.get("transform_id") or ""),
            from_space=_space(payload.get("from_space"), default=SCREEN_PX),
            to_space=_space(payload.get("to_space"), default=CAPTURE_FRAME_PX),
            scale_x=float(payload.get("scale_x", 1.0)),
            scale_y=float(payload.get("scale_y", 1.0)),
            offset_x=float(payload.get("offset_x", 0.0)),
            offset_y=float(payload.get("offset_y", 0.0)),
        )

    def map_point(self, point: Point) -> Point:
        if point.space != self.from_space:
            raise ValueError(
                f"Point space {point.space!r} does not match transform source "
                f"{self.from_space!r}"
            )
        return Point(
            x=(point.x * self.scale_x) + self.offset_x,
            y=(point.y * self.scale_y) + self.offset_y,
            space=self.to_space,
        )

    def map_rect(self, rect: Rect) -> Rect:
        if rect.space != self.from_space:
            raise ValueError(
                f"Rect space {rect.space!r} does not match transform source "
                f"{self.from_space!r}"
            )
        p1 = self.map_point(Point(rect.x, rect.y, rect.space))
        p2 = self.map_point(Point(rect.right, rect.bottom, rect.space))
        x = min(p1.x, p2.x)
        y = min(p1.y, p2.y)
        return Rect(
            x=x,
            y=y,
            width=abs(p2.x - p1.x),
            height=abs(p2.y - p1.y),
            space=self.to_space,
        )

    def inverse(self, *, transform_id: str | None = None) -> "CoordinateTransform":
        if self.scale_x == 0 or self.scale_y == 0:
            raise ValueError("Cannot invert a zero-scale coordinate transform")
        return CoordinateTransform(
            transform_id=transform_id or f"{self.transform_id}_inverse",
            from_space=self.to_space,
            to_space=self.from_space,
            scale_x=1.0 / self.scale_x,
            scale_y=1.0 / self.scale_y,
            offset_x=-self.offset_x / self.scale_x,
            offset_y=-self.offset_y / self.scale_y,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.transform_id,
            "from_space": self.from_space,
            "to_space": self.to_space,
            "scale_x": self.scale_x,
            "scale_y": self.scale_y,
            "offset_x": self.offset_x,
            "offset_y": self.offset_y,
        }


def map_point_through(
    point: Point,
    transforms: Iterable[CoordinateTransform],
    target_space: CoordinateSpace,
) -> Point:
    """Map a point through an explicit ordered transform chain."""

    current = point
    if current.space == target_space:
        return current
    for transform in transforms:
        if transform.from_space != current.space:
            continue
        current = transform.map_point(current)
        if current.space == target_space:
            return current
    raise ValueError(f"No explicit transform chain from {point.space!r} to {target_space!r}")


def map_rect_through(
    rect: Rect,
    transforms: Iterable[CoordinateTransform],
    target_space: CoordinateSpace,
) -> Rect:
    """Map a rectangle through an explicit ordered transform chain."""

    current = rect
    if current.space == target_space:
        return current
    for transform in transforms:
        if transform.from_space != current.space:
            continue
        current = transform.map_rect(current)
        if current.space == target_space:
            return current
    raise ValueError(f"No explicit transform chain from {rect.space!r} to {target_space!r}")
