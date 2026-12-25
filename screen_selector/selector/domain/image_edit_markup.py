"""Qt-free mapping of authored markup through a source-image edit recipe.

Every geometry operation of the image editor is an axis-aligned map of the
pixel plane (shift, quarter turn, mirror, uniform scale), so rectangles,
ellipses, polygons and polylines move exactly. After the map an object is
inside the new image, crosses its border or lies outside it; the caller picks
what happens to the last two groups.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

from visual_authoring.geometry import GeometryBounds

from .geometry import GeometryKind, GeometryV1
from .image_edit import Crop, Flip, ImageEditRecipe, Pad, Resize, Rotate

Point = tuple[float, float]
Size = tuple[int, int]


class Placement(str, Enum):
    INSIDE = "inside"
    PARTIAL = "partial"
    OUTSIDE = "outside"


class Resolution(str, Enum):
    """What happens to an object that does not fit the edited image."""

    CLIP = "clip"  # keep the visible part; aligned with the pixels
    FIT = "fit"  # move inside, shrink when larger; no longer aligned
    KEEP = "keep"  # stay on the original frame
    DELETE = "delete"


PARTIAL_RESOLUTIONS = (Resolution.CLIP, Resolution.FIT, Resolution.KEEP, Resolution.DELETE)
OUTSIDE_RESOLUTIONS = (Resolution.KEEP, Resolution.FIT, Resolution.DELETE)


def _map_point(operation, point: Point, size: Size) -> Point:
    x, y = point
    width, height = size
    if isinstance(operation, Crop):
        return x - operation.rect.x, y - operation.rect.y
    if isinstance(operation, Pad):
        return x + operation.left, y + operation.top
    if isinstance(operation, Rotate):
        turns = operation.quarter_turns
        if turns == 1:
            return height - y, x
        if turns == 2:
            return width - x, height - y
        return y, width - x
    if isinstance(operation, Flip):
        return (width - x, y) if operation.axis == "horizontal" else (x, height - y)
    if isinstance(operation, Resize):
        out_w, out_h = operation.output_size(width, height)
        return x * out_w / width, y * out_h / height
    return x, y


def _size_after(operation, size: Size) -> Size:
    width, height = size
    if isinstance(operation, Crop):
        rect = operation.rect.clamped(width, height)
        return (rect.w, rect.h) if rect is not None else size
    if isinstance(operation, Pad):
        return width + operation.left + operation.right, height + operation.top + operation.bottom
    if isinstance(operation, Rotate) and operation.quarter_turns in {1, 3}:
        return height, width
    if isinstance(operation, Resize):
        return operation.output_size(width, height)
    return size


def map_points(recipe: ImageEditRecipe, points, size: Size) -> tuple[tuple[Point, ...], Size]:
    """Map points from the original image to the result of ``recipe``."""
    current = tuple((float(x), float(y)) for x, y in points)
    current_size = (int(size[0]), int(size[1]))
    for operation in recipe.operations:
        current = tuple(_map_point(operation, point, current_size) for point in current)
        current_size = _size_after(operation, current_size)
    return current, current_size


def result_size(recipe: ImageEditRecipe, size: Size) -> Size:
    current = (int(size[0]), int(size[1]))
    for operation in recipe.operations:
        current = _size_after(operation, current)
    return current


def map_geometry(recipe: ImageEditRecipe, geometry: GeometryV1, size: Size) -> GeometryV1:
    """Exact image of ``geometry`` in the edited image (same kind and source)."""
    if geometry.box is not None:
        box = geometry.box
        corners = ((box.left, box.top), (box.right, box.top),
                   (box.left, box.bottom), (box.right, box.bottom))
        mapped, new_size = map_points(recipe, corners, size)
        bounds = GeometryBounds.from_points(mapped)
        return replace(geometry, box=bounds, source_size=new_size,
                       geometry_revision=geometry.geometry_revision + 1)
    mapped, new_size = map_points(recipe, geometry.points, size)
    return replace(geometry, points=mapped, source_size=new_size,
                   geometry_revision=geometry.geometry_revision + 1)


def _axis_overlap(low: float, high: float, limit: float) -> float:
    if high - low <= 0.0:
        # A horizontal or vertical line: present or absent on this axis.
        return 1.0 if 0.0 <= low <= limit else 0.0
    return max(0.0, min(high, limit) - max(low, 0.0)) / (high - low)


def visible_fraction(geometry: GeometryV1, size: Size) -> float:
    """Share of the bounding box inside the image, 0..1."""
    bounds = geometry.bounds
    return (_axis_overlap(bounds.left, bounds.right, float(size[0]))
            * _axis_overlap(bounds.top, bounds.bottom, float(size[1])))


def classify(geometry: GeometryV1, size: Size, *, min_visible: float = 0.0) -> tuple[Placement, float]:
    bounds = geometry.bounds
    inside = (bounds.left >= 0 and bounds.top >= 0
              and bounds.right <= size[0] and bounds.bottom <= size[1])
    if inside:
        return Placement.INSIDE, 1.0
    fraction = visible_fraction(geometry, size)
    if fraction <= 0.0 or fraction < float(min_visible):
        return Placement.OUTSIDE, fraction
    return Placement.PARTIAL, fraction


def _clip_polygon(points, size: Size):
    """Sutherland–Hodgman clip of a closed ring to the image rectangle."""
    width, height = float(size[0]), float(size[1])
    edges = (
        (lambda p: p[0] >= 0.0, lambda a, b: (0.0, a[1] + (b[1] - a[1]) * (0.0 - a[0]) / (b[0] - a[0]))),
        (lambda p: p[0] <= width, lambda a, b: (width, a[1] + (b[1] - a[1]) * (width - a[0]) / (b[0] - a[0]))),
        (lambda p: p[1] >= 0.0, lambda a, b: (a[0] + (b[0] - a[0]) * (0.0 - a[1]) / (b[1] - a[1]), 0.0)),
        (lambda p: p[1] <= height, lambda a, b: (a[0] + (b[0] - a[0]) * (height - a[1]) / (b[1] - a[1]), height)),
    )
    output = list(points)
    for inside, intersect in edges:
        if not output:
            break
        source, output = output, []
        previous = source[-1]
        for current in source:
            if inside(current):
                if not inside(previous):
                    output.append(intersect(previous, current))
                output.append(current)
            elif inside(previous):
                output.append(intersect(previous, current))
            previous = current
    return tuple(output)


def clip_geometry(geometry: GeometryV1, size: Size) -> GeometryV1 | None:
    """Visible part inside the image; ``None`` when nothing usable remains.

    Rectangles and polygons are clipped exactly. An ellipse keeps its kind
    with the clipped box, and a polyline keeps its points clamped to the
    border: both are approximations of the visible part.
    """
    width, height = float(size[0]), float(size[1])
    if geometry.box is not None:
        box = geometry.box
        left, top = max(box.left, 0.0), max(box.top, 0.0)
        right, bottom = min(box.right, width), min(box.bottom, height)
        if right - left < 1.0 or bottom - top < 1.0:
            return None
        return replace(geometry, box=GeometryBounds(left, top, right, bottom),
                       geometry_revision=geometry.geometry_revision + 1)
    if geometry.kind == GeometryKind.POLYGON:
        clipped = _clip_polygon(geometry.points, size)
        unique = tuple(dict.fromkeys((round(x, 6), round(y, 6)) for x, y in clipped))
        if len(unique) < 3:
            return None
        bounds = GeometryBounds.from_points(unique)
        if bounds.width < 1.0 or bounds.height < 1.0:
            return None
        return replace(geometry, points=unique, geometry_revision=geometry.geometry_revision + 1)
    clamped = tuple((min(max(x, 0.0), width), min(max(y, 0.0), height)) for x, y in geometry.points)
    if len(dict.fromkeys(clamped)) < 2:
        return None
    return replace(geometry, points=clamped, geometry_revision=geometry.geometry_revision + 1)


def fit_geometry(geometry: GeometryV1, size: Size) -> GeometryV1:
    """Move the object inside the image, shrinking it uniformly when larger."""
    bounds = geometry.bounds
    width, height = float(size[0]), float(size[1])
    scale = min(1.0, width / max(bounds.width, 1e-9), height / max(bounds.height, 1e-9))
    new_w, new_h = bounds.width * scale, bounds.height * scale
    left = min(max(bounds.left, 0.0), width - new_w)
    top = min(max(bounds.top, 0.0), height - new_h)
    return geometry.transformed_to_bounds(GeometryBounds(left, top, left + new_w, top + new_h))


def resolve(geometry: GeometryV1, size: Size, placement: Placement,
            resolution: Resolution) -> GeometryV1 | None:
    """Geometry to publish on the edited image; ``None`` means not moved there."""
    if placement is Placement.INSIDE:
        return geometry
    if resolution is Resolution.CLIP and placement is Placement.PARTIAL:
        return clip_geometry(geometry, size)
    if resolution is Resolution.FIT:
        return fit_geometry(geometry, size)
    return None


@dataclass(frozen=True)
class MarkupTransferDecision:
    """User choices for objects that do not fit the edited image."""

    partial: Resolution = Resolution.CLIP
    outside: Resolution = Resolution.KEEP
    min_visible_percent: int = 10

    def __post_init__(self) -> None:
        if self.partial not in PARTIAL_RESOLUTIONS:
            raise ValueError("Unsupported resolution for objects on the border")
        if self.outside not in OUTSIDE_RESOLUTIONS:
            raise ValueError("Unsupported resolution for objects outside the image")
        if not 0 <= int(self.min_visible_percent) <= 100:
            raise ValueError("min_visible_percent must be within 0..100")

    @property
    def min_visible(self) -> float:
        return int(self.min_visible_percent) / 100.0

    def resolution_for(self, placement: Placement) -> Resolution | None:
        if placement is Placement.PARTIAL:
            return self.partial
        if placement is Placement.OUTSIDE:
            return self.outside
        return None
