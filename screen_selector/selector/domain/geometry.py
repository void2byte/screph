"""Versioned, Qt-free geometry shared by Selector domain consumers."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from visual_authoring.geometry import GeometryBounds


GEOMETRY_SCHEMA_VERSION = "screph.geometry.v1"
DEFAULT_COORDINATE_SPACE = "screenshot_raw_px"
MAX_GEOMETRY_POINTS = 8192
MAX_RASTER_PIXELS = 16_777_216
_EPSILON = 1e-7


class GeometryKind(str, Enum):
    RECT = "rect"
    ELLIPSE = "ellipse"
    POLYGON = "polygon"
    POLYLINE = "polyline"


@dataclass(frozen=True, slots=True)
class GeometryV1:
    kind: GeometryKind
    box: GeometryBounds | None = None
    points: tuple[tuple[float, float], ...] = ()
    coordinate_space: str = DEFAULT_COORDINATE_SPACE
    source_size: tuple[int, int] | None = None
    source_revision: str = ""
    geometry_revision: int = 0
    closed: bool = False
    _bounds: GeometryBounds | None = None

    def __post_init__(self) -> None:
        kind = self.kind if isinstance(self.kind, GeometryKind) else GeometryKind(str(self.kind))
        space = str(self.coordinate_space or "").strip().lower()
        if not space:
            raise ValueError("Geometry coordinate_space is required.")
        revision = int(self.geometry_revision)
        if revision < 0:
            raise ValueError("Geometry revision must be non-negative.")
        source_size = self.source_size
        if source_size is not None:
            if len(source_size) != 2:
                raise ValueError("Geometry source_size must contain width and height.")
            source_size = (int(source_size[0]), int(source_size[1]))
            if source_size[0] <= 0 or source_size[1] <= 0:
                raise ValueError("Geometry source dimensions must be positive.")

        points = _normalize_points(self.points)
        box = self.box
        closed = bool(self.closed)
        if kind in {GeometryKind.RECT, GeometryKind.ELLIPSE}:
            if box is None:
                raise ValueError(f"{kind.value} geometry requires a bbox.")
            if points:
                raise ValueError(f"{kind.value} geometry cannot contain points.")
            closed = True
            bounds = box
        else:
            minimum = 3 if kind == GeometryKind.POLYGON else 2
            if len(points) < minimum:
                raise ValueError(f"{kind.value} geometry requires at least {minimum} points.")
            if len(points) > MAX_GEOMETRY_POINTS:
                raise ValueError(
                    f"Geometry has {len(points)} points; maximum is {MAX_GEOMETRY_POINTS}."
                )
            if kind == GeometryKind.POLYGON:
                points = _normalize_polygon_ring(points)
                closed = True
            bounds = GeometryBounds.from_points(points)
            box = None

        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "coordinate_space", space)
        object.__setattr__(self, "source_size", source_size)
        object.__setattr__(self, "source_revision", str(self.source_revision or ""))
        object.__setattr__(self, "geometry_revision", revision)
        object.__setattr__(self, "points", points)
        object.__setattr__(self, "box", box)
        object.__setattr__(self, "closed", closed)
        object.__setattr__(self, "_bounds", bounds)

    @classmethod
    def rect(
        cls,
        bounds: GeometryBounds,
        **context: Any,
    ) -> "GeometryV1":
        return cls(GeometryKind.RECT, box=bounds, **context)

    @classmethod
    def ellipse(
        cls,
        bounds: GeometryBounds,
        **context: Any,
    ) -> "GeometryV1":
        return cls(GeometryKind.ELLIPSE, box=bounds, **context)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "GeometryV1":
        if not isinstance(payload, Mapping):
            raise ValueError("Geometry payload must be an object.")
        if str(payload.get("schema_version") or "") != GEOMETRY_SCHEMA_VERSION:
            raise ValueError("Unsupported geometry schema_version.")
        if str(payload.get("units") or "") != "px":
            raise ValueError("Geometry V1 units must be px.")
        if str(payload.get("origin") or "") != "top_left":
            raise ValueError("Geometry V1 origin must be top_left.")
        bbox_payload = payload.get("bbox")
        if not isinstance(bbox_payload, Mapping):
            raise ValueError("Geometry bbox is required.")
        bbox = GeometryBounds.from_xywh(
            bbox_payload.get("x"),
            bbox_payload.get("y"),
            bbox_payload.get("w"),
            bbox_payload.get("h"),
        )
        source = payload.get("source")
        source = source if isinstance(source, Mapping) else {}
        size_payload = source.get("size_px")
        source_size = None
        if isinstance(size_payload, Mapping):
            source_size = (int(size_payload.get("w", 0)), int(size_payload.get("h", 0)))
        kind = GeometryKind(str(payload.get("type") or ""))
        common = dict(
            coordinate_space=str(payload.get("space") or DEFAULT_COORDINATE_SPACE),
            source_size=source_size,
            source_revision=str(source.get("revision") or ""),
            geometry_revision=int(payload.get("geometry_revision", 0) or 0),
        )
        if kind in {GeometryKind.RECT, GeometryKind.ELLIPSE}:
            geometry = cls(kind, box=bbox, **common)
        else:
            geometry = cls(
                kind,
                points=tuple(payload.get("points") or ()),
                closed=bool(payload.get("closed", kind == GeometryKind.POLYGON)),
                **common,
            )
        if not _bounds_equal(geometry.bounds, bbox):
            raise ValueError("Geometry bbox must equal the computed shape projection.")
        if kind == GeometryKind.POLYGON and payload.get("winding") != "clockwise_screen":
            raise ValueError("Polygon winding must be clockwise_screen.")
        return geometry

    @property
    def bounds(self) -> GeometryBounds:
        assert self._bounds is not None
        return self._bounds

    @property
    def content_hash(self) -> str:
        canonical = json.dumps(
            self.to_payload(),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @property
    def deterministic_revision(self) -> int:
        return int(self.content_hash[:16], 16)

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": GEOMETRY_SCHEMA_VERSION,
            "type": self.kind.value,
            "space": self.coordinate_space,
            "units": "px",
            "origin": "top_left",
            "bbox": self.bounds.to_bbox_payload(),
            "closed": self.closed,
            "geometry_revision": self.geometry_revision,
            "source": {"revision": self.source_revision},
        }
        if self.source_size is not None:
            payload["source"]["size_px"] = {
                "w": self.source_size[0],
                "h": self.source_size[1],
            }
        if self.points:
            payload["points"] = [
                [_json_number(x), _json_number(y)] for x, y in self.points
            ]
        if self.kind == GeometryKind.POLYGON:
            payload["winding"] = "clockwise_screen"
        return payload

    def translated(self, dx: float, dy: float) -> "GeometryV1":
        offset_x = _finite(dx, "dx")
        offset_y = _finite(dy, "dy")
        if self.box is not None:
            bounds = self.bounds
            return replace(
                self,
                box=GeometryBounds(
                    bounds.left + offset_x,
                    bounds.top + offset_y,
                    bounds.right + offset_x,
                    bounds.bottom + offset_y,
                ),
                geometry_revision=self.geometry_revision + 1,
            )
        return replace(
            self,
            points=tuple((x + offset_x, y + offset_y) for x, y in self.points),
            geometry_revision=self.geometry_revision + 1,
        )

    def transformed_to_bounds(self, bounds: GeometryBounds) -> "GeometryV1":
        if self.box is not None:
            return replace(self, box=bounds, geometry_revision=self.geometry_revision + 1)
        old = self.bounds
        scale_x = bounds.width / old.width if old.width > _EPSILON else 1.0
        scale_y = bounds.height / old.height if old.height > _EPSILON else 1.0
        points = tuple(
            (
                bounds.left + (x - old.left) * scale_x,
                bounds.top + (y - old.top) * scale_y,
            )
            for x, y in self.points
        )
        return replace(self, points=points, geometry_revision=self.geometry_revision + 1)

    def grown(self, pixels: float) -> "GeometryV1":
        if self.kind not in {GeometryKind.RECT, GeometryKind.ELLIPSE}:
            raise ValueError("Grow is defined only for rect and ellipse Geometry V1.")
        amount = _finite(pixels, "pixels")
        bounds = self.bounds
        left = bounds.left - amount
        top = bounds.top - amount
        right = bounds.right + amount
        bottom = bounds.bottom + amount
        if right < left:
            left = right = (bounds.left + bounds.right) / 2.0
        if bottom < top:
            top = bottom = (bounds.top + bounds.bottom) / 2.0
        grown = GeometryBounds(
            left,
            top,
            right,
            bottom,
        )
        return replace(self, box=grown, geometry_revision=self.geometry_revision + 1)

    def simplified(
        self,
        *,
        tolerance: float = 0.75,
        max_points: int = MAX_GEOMETRY_POINTS,
    ) -> "GeometryV1":
        if not self.points:
            return self
        limit = max(2, min(int(max_points), MAX_GEOMETRY_POINTS))
        points = _rdp(self.points, max(0.0, float(tolerance)))
        if self.kind == GeometryKind.POLYGON and len(points) < 3:
            points = self.points
        points = _limit_points(points, limit, closed=self.closed)
        return replace(self, points=points, geometry_revision=self.geometry_revision + 1)

    def contains_point(
        self,
        point: tuple[float, float],
        *,
        stroke_width: float = 0.0,
    ) -> bool:
        candidate = (_finite(point[0], "point.x"), _finite(point[1], "point.y"))
        if not self.bounds.contains_point(candidate):
            margin = (
                max(0.0, float(stroke_width)) / 2.0
                if self.kind == GeometryKind.POLYLINE
                else 0.0
            )
            if margin <= 0.0 or not _expanded(self.bounds, margin).contains_point(candidate):
                return False
        if self.kind == GeometryKind.RECT:
            return True
        if self.kind == GeometryKind.ELLIPSE:
            return _ellipse_contains(self.bounds, candidate)
        if self.kind == GeometryKind.POLYGON:
            return _polygon_contains(self.points, candidate)
        radius = max(0.0, float(stroke_width)) / 2.0
        return radius > 0.0 and any(
            _distance_to_segment(candidate, start, end) <= radius + _EPSILON
            for start, end in self._segments()
        )

    def contains_geometry(self, other: "GeometryV1") -> bool:
        self._require_same_space(other)
        if not self.bounds.contains(other.bounds):
            return False
        if self.kind == GeometryKind.RECT:
            return True
        points = other._containment_points()
        if not points or not all(self.contains_point(point) for point in points):
            return False
        for start, end in other._segments():
            for ratio in (0.25, 0.5, 0.75):
                point = (
                    start[0] + (end[0] - start[0]) * ratio,
                    start[1] + (end[1] - start[1]) * ratio,
                )
                if not self.contains_point(point):
                    return False
        return True

    def contains_geometry_exact(
        self,
        other: "GeometryV1",
        *,
        other_stroke_width: float | None = None,
    ) -> bool:
        """Contain a complete boundary without point-sampling shortcuts.

        Boundary contact is contained.  A polyline is treated as its visible
        capsule footprint and therefore requires an explicit positive width.
        """

        self._require_same_space(other)
        if self.kind == GeometryKind.POLYLINE:
            raise ValueError("Open geometry cannot contain another geometry.")
        if other.kind == GeometryKind.POLYLINE:
            if other_stroke_width is None or float(other_stroke_width) <= 0.0:
                raise ValueError("Polyline containment requires a positive stroke width.")
            return _contains_stroked_polyline(
                self,
                other,
                float(other_stroke_width),
            )
        if not self.bounds.contains(other.bounds):
            return False
        if self.kind == GeometryKind.RECT:
            return True
        if self.kind == GeometryKind.ELLIPSE:
            if other.kind == GeometryKind.ELLIPSE:
                return _ellipse_contains_ellipse(self.bounds, other.bounds)
            return all(self.contains_point(point) for point in other._containment_points())
        if other.kind == GeometryKind.ELLIPSE:
            return _polygon_contains_ellipse(self.points, other.bounds)
        points = other._containment_points()
        if not points or not all(self.contains_point(point) for point in points):
            return False
        return all(
            _segment_within_polygon(start, end, self.points)
            for start, end in other._segments()
        )

    def intersects(self, other: "GeometryV1") -> bool:
        self._require_same_space(other)
        if not self.bounds.intersects(other.bounds):
            return False
        if self.kind == GeometryKind.RECT and other.kind == GeometryKind.RECT:
            return True
        if any(self.contains_point(point) for point in other._containment_points()):
            return True
        if any(other.contains_point(point) for point in self._containment_points()):
            return True
        if self.kind == GeometryKind.ELLIPSE:
            if any(
                _segment_intersects_ellipse(start, end, self.bounds)
                for start, end in other._segments()
            ):
                return True
        if other.kind == GeometryKind.ELLIPSE:
            if any(
                _segment_intersects_ellipse(start, end, other.bounds)
                for start, end in self._segments()
            ):
                return True
        return any(
            _segments_intersect(first_start, first_end, second_start, second_end)
            for first_start, first_end in self._segments()
            for second_start, second_end in other._segments()
        )

    def rasterize(
        self,
        width: int,
        height: int,
        *,
        offset: tuple[float, float] = (0.0, 0.0),
        stroke_width: float = 1.0,
    ) -> tuple[bytes, ...]:
        mask_width = int(width)
        mask_height = int(height)
        if mask_width < 0 or mask_height < 0:
            raise ValueError("Mask dimensions must be non-negative.")
        if mask_width * mask_height > MAX_RASTER_PIXELS:
            raise ValueError("Geometry mask exceeds the rasterization limit.")
        offset_x = _finite(offset[0], "offset.x")
        offset_y = _finite(offset[1], "offset.y")
        if self.kind == GeometryKind.RECT:
            # Rectangle membership separates into independent axes. Keep the
            # exact point rounding and bounds predicate used by contains_point,
            # but evaluate O(width + height), not one Python call per pixel.
            bounds = self.bounds
            row = bytes(bounds.contains_point((_finite(offset_x + x + 0.5, "point.x"), bounds.top))
                        for x in range(mask_width))
            empty = bytes(mask_width)
            return tuple(row if bounds.contains_point((bounds.left, _finite(offset_y + y + 0.5, "point.y")))
                         else empty for y in range(mask_height))
        return tuple(
            bytes(
                1
                if self.contains_point(
                    (offset_x + x + 0.5, offset_y + y + 0.5),
                    stroke_width=stroke_width,
                )
                else 0
                for x in range(mask_width)
            )
            for y in range(mask_height)
        )

    def _require_same_space(self, other: "GeometryV1") -> None:
        if self.coordinate_space != other.coordinate_space:
            raise ValueError("Geometry predicates require the same coordinate space.")
        if (
            self.source_revision
            and other.source_revision
            and self.source_revision != other.source_revision
        ):
            raise ValueError("Geometry predicates require the same source revision.")

    def _containment_points(self) -> tuple[tuple[float, float], ...]:
        if self.kind in {GeometryKind.POLYGON, GeometryKind.POLYLINE}:
            return self.points
        if self.kind == GeometryKind.RECT:
            return _rect_points(self.bounds)
        return _ellipse_points(self.bounds, 96)

    def _segments(self) -> tuple[tuple[tuple[float, float], tuple[float, float]], ...]:
        if self.kind == GeometryKind.ELLIPSE:
            points = _ellipse_points(self.bounds, 96)
            return _point_segments(points, closed=True)
        if self.kind == GeometryKind.RECT:
            return _point_segments(_rect_points(self.bounds), closed=True)
        return _point_segments(self.points, closed=self.closed)


def _finite(value: object, name: str) -> float:
    try:
        normalized = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not math.isfinite(normalized):
        raise ValueError(f"{name} must be a finite number.")
    return round(normalized, 6)


def _json_number(value: float) -> int | float:
    rounded = round(float(value), 6)
    return int(rounded) if rounded.is_integer() else rounded


def _bounds_equal(first: GeometryBounds, second: GeometryBounds) -> bool:
    return all(
        abs(left - right) <= 1e-6
        for left, right in zip(first.as_tuple(), second.as_tuple())
    )


def _normalize_points(points: Iterable[Sequence[object]]) -> tuple[tuple[float, float], ...]:
    result: list[tuple[float, float]] = []
    for index, point in enumerate(points):
        if not isinstance(point, Sequence) or isinstance(point, (str, bytes)) or len(point) != 2:
            raise ValueError(f"Geometry point {index} must contain exactly x and y.")
        candidate = (_finite(point[0], f"points[{index}].x"), _finite(point[1], f"points[{index}].y"))
        if not result or candidate != result[-1]:
            result.append(candidate)
    return tuple(result)


def _normalize_polygon_ring(points: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float], ...]:
    if _points_are_closed(points):
        points = points[:-1]
    if len(points) < 3 or abs(_signed_area(points)) <= _EPSILON:
        raise ValueError("Polygon ring must contain a non-zero area.")
    if _signed_area(points) < 0:
        points = tuple(reversed(points))
    start = min(range(len(points)), key=lambda index: points[index])
    return points[start:] + points[:start]


def _signed_area(points: Sequence[tuple[float, float]]) -> float:
    return sum(
        x1 * y2 - x2 * y1
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1])
    ) / 2.0


def _points_are_closed(points: Sequence[tuple[float, float]], tolerance: float = 1.0) -> bool:
    return len(points) >= 3 and (
        abs(points[0][0] - points[-1][0]) <= tolerance
        and abs(points[0][1] - points[-1][1]) <= tolerance
    )


def _rect_points(bounds: GeometryBounds) -> tuple[tuple[float, float], ...]:
    return (
        (bounds.left, bounds.top),
        (bounds.right, bounds.top),
        (bounds.right, bounds.bottom),
        (bounds.left, bounds.bottom),
    )


def _ellipse_points(bounds: GeometryBounds, count: int) -> tuple[tuple[float, float], ...]:
    center_x, center_y = bounds.center
    radius_x = bounds.width / 2.0
    radius_y = bounds.height / 2.0
    return tuple(
        (
            center_x + radius_x * math.cos(index * math.tau / count),
            center_y + radius_y * math.sin(index * math.tau / count),
        )
        for index in range(count)
    )


def _point_segments(
    points: Sequence[tuple[float, float]],
    *,
    closed: bool,
) -> tuple[tuple[tuple[float, float], tuple[float, float]], ...]:
    segments = list(zip(points, points[1:]))
    if closed and len(points) > 2:
        segments.append((points[-1], points[0]))
    return tuple(segments)


def _ellipse_contains(bounds: GeometryBounds, point: tuple[float, float]) -> bool:
    if bounds.width <= _EPSILON or bounds.height <= _EPSILON:
        return False
    center_x, center_y = bounds.center
    normalized_x = (point[0] - center_x) / (bounds.width / 2.0)
    normalized_y = (point[1] - center_y) / (bounds.height / 2.0)
    return normalized_x * normalized_x + normalized_y * normalized_y <= 1.0 + _EPSILON


def _polygon_contains(points: Sequence[tuple[float, float]], point: tuple[float, float]) -> bool:
    inside = False
    x, y = point
    for start, end in _point_segments(points, closed=True):
        if _distance_to_segment(point, start, end) <= _EPSILON:
            return True
        x1, y1 = start
        x2, y2 = end
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
    return inside


def _distance_to_segment(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    if abs(dx) <= _EPSILON and abs(dy) <= _EPSILON:
        return math.hypot(point[0] - start[0], point[1] - start[1])
    ratio = max(0.0, min(1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(point[0] - (start[0] + ratio * dx), point[1] - (start[1] + ratio * dy))


def _segments_intersect(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> bool:
    def orientation(first, second, third) -> float:
        return (second[0] - first[0]) * (third[1] - first[1]) - (second[1] - first[1]) * (third[0] - first[0])

    values = orientation(a, b, c), orientation(a, b, d), orientation(c, d, a), orientation(c, d, b)
    if values[0] * values[1] < -_EPSILON and values[2] * values[3] < -_EPSILON:
        return True
    return (
        abs(values[0]) <= _EPSILON and _distance_to_segment(c, a, b) <= _EPSILON
        or abs(values[1]) <= _EPSILON and _distance_to_segment(d, a, b) <= _EPSILON
        or abs(values[2]) <= _EPSILON and _distance_to_segment(a, c, d) <= _EPSILON
        or abs(values[3]) <= _EPSILON and _distance_to_segment(b, c, d) <= _EPSILON
    )


def _segment_intersects_ellipse(start: tuple[float, float], end: tuple[float, float], bounds: GeometryBounds) -> bool:
    if bounds.width <= _EPSILON or bounds.height <= _EPSILON:
        return False
    center_x, center_y = bounds.center
    radius_x = bounds.width / 2.0
    radius_y = bounds.height / 2.0
    x1 = (start[0] - center_x) / radius_x
    y1 = (start[1] - center_y) / radius_y
    dx = (end[0] - start[0]) / radius_x
    dy = (end[1] - start[1]) / radius_y
    a = dx * dx + dy * dy
    b = 2.0 * (x1 * dx + y1 * dy)
    c = x1 * x1 + y1 * y1 - 1.0
    if a <= _EPSILON:
        return c <= _EPSILON
    discriminant = b * b - 4.0 * a * c
    if discriminant < -_EPSILON:
        return False
    root = math.sqrt(max(0.0, discriminant))
    return any(-_EPSILON <= value <= 1.0 + _EPSILON for value in ((-b - root) / (2.0 * a), (-b + root) / (2.0 * a)))


def _contains_stroked_polyline(
    area: GeometryV1,
    candidate: GeometryV1,
    stroke_width: float,
) -> bool:
    radius = stroke_width / 2.0
    footprint_bounds = _expanded(candidate.bounds, radius)
    if not area.bounds.contains(footprint_bounds):
        return False
    if area.kind == GeometryKind.RECT:
        inner = GeometryBounds(
            area.bounds.left + radius,
            area.bounds.top + radius,
            area.bounds.right - radius,
            area.bounds.bottom - radius,
        )
        return all(inner.contains_point(point) for point in candidate.points)
    if area.kind == GeometryKind.ELLIPSE:
        return all(
            _ellipse_contains_ellipse(
                area.bounds,
                GeometryBounds(
                    point[0] - radius,
                    point[1] - radius,
                    point[0] + radius,
                    point[1] + radius,
                ),
            )
            for point in candidate.points
        )

    boundary_segments = _point_segments(area.points, closed=True)
    for start, end in candidate._segments():
        if not _segment_within_polygon(start, end, area.points):
            return False
        if any(
            _segment_distance(start, end, boundary_start, boundary_end)
            < radius - _EPSILON
            for boundary_start, boundary_end in boundary_segments
        ):
            return False
    return True


def _ellipse_contains_ellipse(
    outer: GeometryBounds,
    inner: GeometryBounds,
) -> bool:
    if outer.width <= _EPSILON or outer.height <= _EPSILON:
        return False
    outer_x, outer_y = outer.center
    inner_x, inner_y = inner.center
    outer_rx = outer.width / 2.0
    outer_ry = outer.height / 2.0
    inner_rx = inner.width / 2.0
    inner_ry = inner.height / 2.0
    dx = inner_x - outer_x
    dy = inner_y - outer_y
    a = inner_rx * inner_rx / (outer_rx * outer_rx)
    b = inner_ry * inner_ry / (outer_ry * outer_ry)
    c = 2.0 * dx * inner_rx / (outer_rx * outer_rx)
    d = 2.0 * dy * inner_ry / (outer_ry * outer_ry)
    e = dx * dx / (outer_rx * outer_rx) + dy * dy / (outer_ry * outer_ry)

    derivative = (
        -d,
        -4.0 * (b - a) - 2.0 * c,
        0.0,
        4.0 * (b - a) - 2.0 * c,
        d,
    )
    candidates = [math.pi]
    candidates.extend(2.0 * math.atan(root) for root in _real_polynomial_roots(derivative))

    def value(angle: float) -> float:
        cosine = math.cos(angle)
        sine = math.sin(angle)
        return (
            a * cosine * cosine
            + b * sine * sine
            + c * cosine
            + d * sine
            + e
        )

    return max(value(angle) for angle in candidates) <= 1.0 + 1e-6


def _real_polynomial_roots(
    coefficients: Sequence[float],
) -> tuple[float, ...]:
    values = list(float(value) for value in coefficients)
    while values and abs(values[0]) <= _EPSILON:
        values.pop(0)
    degree = len(values) - 1
    if degree <= 0:
        return ()
    if degree == 1:
        return (-values[1] / values[0],)

    derivative = tuple(
        values[index] * (degree - index)
        for index in range(degree)
    )
    critical = sorted(_real_polynomial_roots(derivative))
    bound = 1.0 + max(abs(value / values[0]) for value in values[1:])
    points = [-bound, *[value for value in critical if -bound < value < bound], bound]

    def evaluate(value: float) -> float:
        result = 0.0
        for coefficient in values:
            result = result * value + coefficient
        return result

    roots: list[float] = []
    for point in points[1:-1]:
        if abs(evaluate(point)) <= 1e-9:
            roots.append(point)
    for left, right in zip(points, points[1:]):
        left_value = evaluate(left)
        right_value = evaluate(right)
        if abs(left_value) <= 1e-9:
            roots.append(left)
            continue
        if abs(right_value) <= 1e-9:
            roots.append(right)
            continue
        if left_value * right_value > 0.0:
            continue
        for _ in range(80):
            middle = (left + right) / 2.0
            middle_value = evaluate(middle)
            if abs(middle_value) <= 1e-12:
                left = right = middle
                break
            if left_value * middle_value <= 0.0:
                right = middle
                right_value = middle_value
            else:
                left = middle
                left_value = middle_value
        roots.append((left + right) / 2.0)
    unique: list[float] = []
    for root in sorted(roots):
        if not unique or abs(root - unique[-1]) > 1e-7:
            unique.append(root)
    return tuple(unique)


def _polygon_contains_ellipse(
    polygon: Sequence[tuple[float, float]],
    ellipse: GeometryBounds,
) -> bool:
    if ellipse.width <= _EPSILON or ellipse.height <= _EPSILON:
        return _polygon_contains(polygon, ellipse.center)
    center_x, center_y = ellipse.center
    boundary_point = (center_x + ellipse.width / 2.0, center_y)
    if not _polygon_contains(polygon, boundary_point):
        return False
    return not any(
        _segment_crosses_ellipse_boundary(start, end, ellipse)
        for start, end in _point_segments(polygon, closed=True)
    )


def _segment_crosses_ellipse_boundary(
    start: tuple[float, float],
    end: tuple[float, float],
    bounds: GeometryBounds,
) -> bool:
    center_x, center_y = bounds.center
    radius_x = bounds.width / 2.0
    radius_y = bounds.height / 2.0
    x1 = (start[0] - center_x) / radius_x
    y1 = (start[1] - center_y) / radius_y
    dx = (end[0] - start[0]) / radius_x
    dy = (end[1] - start[1]) / radius_y
    quadratic = dx * dx + dy * dy
    linear = 2.0 * (x1 * dx + y1 * dy)
    constant = x1 * x1 + y1 * y1 - 1.0
    discriminant = linear * linear - 4.0 * quadratic * constant
    if quadratic <= _EPSILON or discriminant <= _EPSILON:
        return False
    root = math.sqrt(discriminant)
    return any(
        _EPSILON < value < 1.0 - _EPSILON
        for value in (
            (-linear - root) / (2.0 * quadratic),
            (-linear + root) / (2.0 * quadratic),
        )
    )


def _segment_within_polygon(
    start: tuple[float, float],
    end: tuple[float, float],
    polygon: Sequence[tuple[float, float]],
) -> bool:
    if _distance_to_segment(start, start, end) <= _EPSILON and start == end:
        return _polygon_contains(polygon, start)
    parameters = [0.0, 1.0]
    for boundary_start, boundary_end in _point_segments(polygon, closed=True):
        parameters.extend(
            _segment_intersection_parameters(
                start,
                end,
                boundary_start,
                boundary_end,
            )
        )
    ordered: list[float] = []
    for value in sorted(max(0.0, min(1.0, item)) for item in parameters):
        if not ordered or abs(value - ordered[-1]) > 1e-8:
            ordered.append(value)
    for left, right in zip(ordered, ordered[1:]):
        if right - left <= 1e-8:
            continue
        ratio = (left + right) / 2.0
        point = (
            start[0] + (end[0] - start[0]) * ratio,
            start[1] + (end[1] - start[1]) * ratio,
        )
        if not _polygon_contains(polygon, point):
            return False
    return True


def _segment_intersection_parameters(
    start: tuple[float, float],
    end: tuple[float, float],
    boundary_start: tuple[float, float],
    boundary_end: tuple[float, float],
) -> tuple[float, ...]:
    rx = end[0] - start[0]
    ry = end[1] - start[1]
    sx = boundary_end[0] - boundary_start[0]
    sy = boundary_end[1] - boundary_start[1]
    denominator = rx * sy - ry * sx
    qx = boundary_start[0] - start[0]
    qy = boundary_start[1] - start[1]
    if abs(denominator) > _EPSILON:
        ratio = (qx * sy - qy * sx) / denominator
        boundary_ratio = (qx * ry - qy * rx) / denominator
        if (
            -_EPSILON <= ratio <= 1.0 + _EPSILON
            and -_EPSILON <= boundary_ratio <= 1.0 + _EPSILON
        ):
            return (ratio,)
        return ()
    if abs(qx * ry - qy * rx) > _EPSILON:
        return ()
    length_squared = rx * rx + ry * ry
    if length_squared <= _EPSILON:
        return (0.0,)
    return (
        (qx * rx + qy * ry) / length_squared,
        ((boundary_end[0] - start[0]) * rx + (boundary_end[1] - start[1]) * ry)
        / length_squared,
    )


def _segment_distance(
    first_start: tuple[float, float],
    first_end: tuple[float, float],
    second_start: tuple[float, float],
    second_end: tuple[float, float],
) -> float:
    if _segments_intersect(first_start, first_end, second_start, second_end):
        return 0.0
    return min(
        _distance_to_segment(first_start, second_start, second_end),
        _distance_to_segment(first_end, second_start, second_end),
        _distance_to_segment(second_start, first_start, first_end),
        _distance_to_segment(second_end, first_start, first_end),
    )


def _expanded(bounds: GeometryBounds, amount: float) -> GeometryBounds:
    return GeometryBounds(bounds.left - amount, bounds.top - amount, bounds.right + amount, bounds.bottom + amount)


def _limit_points(
    points: tuple[tuple[float, float], ...],
    limit: int,
    *,
    closed: bool,
) -> tuple[tuple[float, float], ...]:
    if len(points) <= limit:
        return points
    step = (len(points) - 1) / float(limit - 1)
    limited = tuple(points[round(index * step)] for index in range(limit))
    if closed and limited[-1] == limited[0]:
        limited = limited[:-1]
    return limited


def _rdp(
    points: tuple[tuple[float, float], ...],
    tolerance: float,
) -> tuple[tuple[float, float], ...]:
    if len(points) <= 2 or tolerance <= 0:
        return points
    start, end = points[0], points[-1]
    distances = [_distance_to_segment(point, start, end) for point in points[1:-1]]
    if not distances:
        return points
    distance = max(distances)
    if distance <= tolerance:
        return start, end
    index = distances.index(distance) + 1
    left = _rdp(points[: index + 1], tolerance)
    right = _rdp(points[index:], tolerance)
    return left[:-1] + right


__all__ = [
    "DEFAULT_COORDINATE_SPACE",
    "GEOMETRY_SCHEMA_VERSION",
    "MAX_GEOMETRY_POINTS",
    "MAX_RASTER_PIXELS",
    "GeometryBounds",
    "GeometryKind",
    "GeometryV1",
]
