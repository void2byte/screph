"""Where the markup of each image is: bounds by authored frame reference.

Read-only. A subject belongs to an image by its authored
``geometry_source_frame_ref`` (``asset@revision:ordinal``), the same identity
the frame filter and the frame highlight use; nothing is inferred from file
names or from the frame shown on Canvas. Markup without that reference, and
geometry outside image pixels, takes no part: such an image is shown whole.
"""

from __future__ import annotations

from collections.abc import Mapping

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.markup_crop_view import Bounds, union_bounds

from .authoring.frame_scope import parse_source_frame_ref

IMAGE_PIXELS = "screenshot_raw_px"


def subject_bounds(subject) -> list[Bounds]:
    """Boxes of one element or feature in pixels of its image."""
    boxes: list[Bounds] = []
    if isinstance(subject, ImagePrimitiveFeature):
        geometry = subject.geometry.geometry_v1 if subject.geometry is not None else None
        for point in (subject.point, subject.target_point):
            space = getattr(getattr(point, "space", None), "value", "")
            if point is not None and space == IMAGE_PIXELS:
                boxes.append((point.x, point.y, point.x + 1, point.y + 1))
    else:
        geometry = getattr(subject, "geometry_v1", None)
    if geometry is not None and geometry.coordinate_space == IMAGE_PIXELS:
        bounds = geometry.bounds
        boxes.append((bounds.left, bounds.top, bounds.right, bounds.bottom))
    return boxes


def markup_bounds_by_frame_ref(elements: Mapping, features: Mapping) -> dict[str, Bounds]:
    """Authored frame reference -> the box around all markup of that image."""
    boxes: dict[str, list[Bounds]] = {}
    for subject in (*elements.values(), *features.values()):
        properties = getattr(subject, "properties", None)
        if not isinstance(properties, Mapping):
            continue
        token = properties.get("geometry_source_frame_ref")
        if not isinstance(token, str) or parse_source_frame_ref(token) is None:
            continue
        try:
            found = subject_bounds(subject)
        except (AttributeError, TypeError, ValueError):
            continue
        if found:
            boxes.setdefault(token, []).extend(found)
    result: dict[str, Bounds] = {}
    for token, items in boxes.items():
        bounds = union_bounds(items)
        if bounds is not None:
            result[token] = bounds
    return result


def frame_refs_by_index(tokens, mapping: TimelineMappingService | None) -> dict[int, str]:
    """Timeline frame index -> the authored reference placed on that frame."""
    if mapping is None:
        return {}
    frames: dict[int, str] = {}
    for token in tokens:
        ref = parse_source_frame_ref(token)
        if ref is None:
            continue
        for placement in mapping.project_source_ref(ref):
            frames.setdefault(int(placement.timeline_frame_index), token)
    return frames


__all__ = ["frame_refs_by_index", "markup_bounds_by_frame_ref", "subject_bounds"]
