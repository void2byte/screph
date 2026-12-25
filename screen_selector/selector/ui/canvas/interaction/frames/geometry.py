"""Spatial priority shared by ordinary, dataset and feature frames."""

import logging
import math

logger = logging.getLogger(__name__)


from screen_selector.selector.application.authoring.availability import frame_geometry
from screen_selector.selector.domain.features import FeatureGeometry, ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement

_BUILTIN_FRAME_TYPES = (ScreenElement, ImagePrimitiveFeature)


def _outside_builtin_box(item, point) -> bool:
    """Reject distant built-in boxes without constructing their GeometryV1."""
    try:
        if type(item) is ScreenElement and item.geometry_type in {"rect", "ellipse"}:
            left, top, right, bottom = item.x1, item.y1, item.x2, item.y2
        elif type(item) is ImagePrimitiveFeature:
            feature_geometry = item.geometry
            if (
                type(feature_geometry) is not FeatureGeometry
                or str(feature_geometry.type or "").strip().lower() not in {"rect", "ellipse"}
            ):
                return False
            left, top = feature_geometry.x, feature_geometry.y
            right = left + feature_geometry.w
            bottom = top + feature_geometry.h
        else:
            return False
        x, y = float(point.x()), float(point.y())
        if not all(math.isfinite(value) for value in (left, top, right, bottom, x, y)):
            return False
        if right < left or bottom < top:
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    # GeometryBounds.contains_point includes a 1e-7 boundary tolerance.
    tolerance = 1e-7
    return (
        x < left - tolerance or x > right + tolerance
        or y < top - tolerance or y > bottom + tolerance
    )


def frame_may_contain_point(item, point, *, point_radius=8.0) -> bool:
    """Conservative preflight; point_radius is already in image coordinates."""
    if type(item) not in _BUILTIN_FRAME_TYPES:
        return True
    try:
        for anchor in (getattr(item, "point", None), getattr(item, "target_point", None)):
            if anchor is not None:
                dx, dy = point.x() - anchor.x, point.y() - anchor.y
                if dx * dx + dy * dy <= point_radius * point_radius:
                    return True
        return not _outside_builtin_box(item, point)
    except Exception:
        # Malformed visible objects still reach the existing exact validation;
        # malformed objects outside the source scope remain invisible.
        return True


def geometry_contains_point(geometry, point, *, stroke_width):
    try:
        return geometry.contains_point(
            (float(point.x()), float(point.y())), stroke_width=stroke_width
        )
    except (TypeError, ValueError, AttributeError):
        logger.exception("Frame geometry contract failed during hit-test")
        return False


def frame_contains_point(item, point, *, stroke_width, point_radius=8.0):
    # The caller converts the screen-sized point radius to image coordinates.
    # Pixel/target markers are explicit point objects, not extended frame bounds.
    for anchor in (getattr(item, "point", None), getattr(item, "target_point", None)):
        if anchor is not None:
            dx, dy = point.x() - anchor.x, point.y() - anchor.y
            if dx * dx + dy * dy <= point_radius * point_radius:
                return True
    if _outside_builtin_box(item, point):
        return False
    geometry = frame_geometry(item)
    return geometry is not None and geometry_contains_point(
        geometry, point, stroke_width=stroke_width
    )


def frame_pick_key(item):
    """Smallest containing bounds first; ties never depend on insertion order.

    Geometry and visibility must be tested before sorting. Point features keep
    their existing hit radius and receive the priority of a zero-area object.
    """
    geometry = frame_geometry(item)
    if geometry is None:
        return (0.0, 0.0, 0.0, 0.0, str(item.id))
    bounds = geometry.bounds
    return (
        bounds.width * bounds.height,
        bounds.width + bounds.height,
        bounds.left,
        bounds.top,
        str(item.id),
    )


def order_containing_frames(items):
    return tuple(sorted(items, key=frame_pick_key))
