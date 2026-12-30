"""A snapshot of the markup of each image for the timeline previews.

Read-only and plain data: boxes ``(kind, left, top, right, bottom)`` in
pixels of the image, kind ``element``, ``feature`` or ``point``, and an empty
``unreviewed`` box at the corner of a frame which an agent has made and nobody
has looked at yet. A subject
belongs to an image by its authored ``geometry_source_frame_ref``, the same
identity the frame filter, the frame highlight and the crop view use.
The timeline paints these boxes into its cached previews; it never reads the
live markup.
"""

from __future__ import annotations

from collections.abc import Mapping

from screen_selector.capture.domain.temporal_identity import TimelineMappingService

from .agent_region_review import awaits_review
from .authoring.frame_scope import parse_source_frame_ref
from .markup_crop_view import frame_refs_by_index, subject_bounds

# A preview shows where markup is; a dense image keeps its first boxes.
MAX_BOXES_PER_IMAGE = 256

MarkupBox = tuple[str, float, float, float, float]


def _boxes(subject, kind: str) -> list[MarkupBox]:
    result = []
    for left, top, right, bottom in subject_bounds(subject):
        shape = "point" if right - left <= 1 and bottom - top <= 1 else kind
        result.append((shape, float(left), float(top), float(right), float(bottom)))
    if result and awaits_review(subject):
        _shape, _left, top, right, _bottom = result[0]
        result.append(("unreviewed", right, top, right, top))
    return result


def markup_boxes_by_frame_ref(elements: Mapping, features: Mapping) -> dict[str, tuple[MarkupBox, ...]]:
    """Authored frame reference -> boxes of every element and feature on that image."""
    boxes: dict[str, list[MarkupBox]] = {}
    for kind, subjects in (("element", elements), ("feature", features)):
        for subject in subjects.values():
            properties = getattr(subject, "properties", None)
            if not isinstance(properties, Mapping):
                continue
            token = properties.get("geometry_source_frame_ref")
            if not isinstance(token, str) or parse_source_frame_ref(token) is None:
                continue
            items = boxes.setdefault(token, [])
            if len(items) >= MAX_BOXES_PER_IMAGE:
                continue
            try:
                items.extend(_boxes(subject, kind))
            except (AttributeError, TypeError, ValueError):
                continue
    return {token: tuple(items[:MAX_BOXES_PER_IMAGE]) for token, items in boxes.items() if items}


def markup_snapshot_by_frame(elements: Mapping, features: Mapping,
                             mapping: TimelineMappingService | None) -> dict[int, tuple[MarkupBox, ...]]:
    """Timeline frame index -> the boxes of the image placed on that frame."""
    by_ref = markup_boxes_by_frame_ref(elements, features)
    return {frame: by_ref[token] for frame, token in frame_refs_by_index(by_ref, mapping).items()}


__all__ = ["MAX_BOXES_PER_IMAGE", "MarkupBox", "markup_boxes_by_frame_ref", "markup_snapshot_by_frame"]
