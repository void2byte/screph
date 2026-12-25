"""Read-only projection of authored branch bindings into Capture placements."""
from __future__ import annotations

from collections.abc import Mapping
from itertools import chain

from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelineMappingService

from .subtree import element_subtree_ids


def parse_source_frame_ref(value: object) -> SourceFrameRef | None:
    """Parse the authored ``asset@revision:ordinal`` token, never an ordinal alone."""
    if not isinstance(value, str):
        return None
    source, separator, ordinal_text = value.rpartition(":")
    asset_id, revision_separator, revision_id = source.partition("@")
    if (not separator or not revision_separator or not asset_id or not revision_id
            or not ordinal_text.isdecimal()):
        return None
    try:
        return SourceFrameRef(asset_id, revision_id, int(ordinal_text))
    except ValueError:
        return None


def markup_frame_indices(
    elements: Mapping,
    features: Mapping,
    root_id: str | None,
    mapping: TimelineMappingService | None,
) -> tuple[int, ...]:
    """Return all exact placements of markup in the requested canonical branch.

    Ancestors shown as graph context and association links do not join the
    branch. A feature root contains only itself. Missing bindings, obsolete
    source revisions and unavailable roots produce no inferred frame.
    Image-series file names and their unqualified capture ordinals are not
    source identities. Work follows authored objects and matching placements,
    rather than the number of frames in the timeline.
    """
    if mapping is None:
        return ()
    if root_id is None:
        subjects = chain(elements.values(), features.values())
    elif root_id in elements:
        identifiers = set(element_subtree_ids(elements, (root_id,))).intersection(elements)
        subjects = chain((elements[key] for key in identifiers),
                         (feature for feature in features.values()
                          if feature.owner_element_id in identifiers))
    elif root_id in features:
        subjects = (features[root_id],)
    else:
        return ()
    refs = set()
    for subject in subjects:
        properties = getattr(subject, "properties", None)
        if isinstance(properties, Mapping):
            ref = parse_source_frame_ref(properties.get("geometry_source_frame_ref"))
            if ref is not None:
                refs.add(ref)
    return tuple(sorted({placement.timeline_frame_index for placement in mapping.project_source_refs(refs)}))


def markup_subjects_in_frame_ranges(
    elements: Mapping,
    features: Mapping,
    ranges,
    mapping: TimelineMappingService | None,
) -> dict[str, list[str]]:
    """Element and feature IDs whose authored source frame is placed in any range.

    Same identity rules as :func:`frame_markup_subjects`; ranges are inclusive
    ``(start, end)`` timeline frame indices.
    """
    spans = [(int(start), int(end)) for start, end in ranges]
    if mapping is None or not spans:
        return {"element_ids": [], "feature_ids": []}
    placed: dict[SourceFrameRef, bool] = {}

    def in_ranges(subject) -> bool:
        properties = getattr(subject, "properties", None)
        if not isinstance(properties, Mapping):
            return False
        ref = parse_source_frame_ref(properties.get("geometry_source_frame_ref"))
        if ref is None:
            return False
        if ref not in placed:
            placed[ref] = any(start <= placement.timeline_frame_index <= end
                              for placement in mapping.project_source_ref(ref) for start, end in spans)
        return placed[ref]

    return {"element_ids": sorted(str(key) for key, item in elements.items() if in_ranges(item)),
            "feature_ids": sorted(str(key) for key, item in features.items() if in_ranges(item))}


def frame_markup_subjects(
    elements: Mapping,
    features: Mapping,
    frame_index: int,
    mapping: TimelineMappingService | None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return element and feature IDs placed exactly on one canonical frame.

    The same identity rules as :func:`markup_frame_indices` apply: only an
    authored ``asset@revision:ordinal`` reference projected through the
    current mapping places a subject on a frame. Nothing is inferred from
    file names, image series or the frame currently shown on Canvas.
    """
    if mapping is None or frame_index is None or frame_index < 0:
        return (), ()
    placed: dict[SourceFrameRef, bool] = {}

    def on_frame(subject) -> bool:
        properties = getattr(subject, "properties", None)
        if not isinstance(properties, Mapping):
            return False
        ref = parse_source_frame_ref(properties.get("geometry_source_frame_ref"))
        if ref is None:
            return False
        if ref not in placed:
            placed[ref] = any(placement.timeline_frame_index == frame_index
                              for placement in mapping.project_source_ref(ref))
        return placed[ref]

    element_ids = tuple(sorted(str(key) for key, item in elements.items() if on_frame(item)))
    feature_ids = tuple(sorted(str(key) for key, item in features.items() if on_frame(item)))
    return element_ids, feature_ids
