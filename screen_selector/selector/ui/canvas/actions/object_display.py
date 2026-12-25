"""Source filtering and transient selection cleanup owned by CanvasController."""

from __future__ import annotations

from typing import TYPE_CHECKING

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.canvas_object_display import (
    CanvasObjectDisplayMode,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController


def set_object_display_mode(
    controller: CanvasController,
    mode: CanvasObjectDisplayMode | str,
    *,
    dataset: bool = False,
) -> bool:
    mode = CanvasObjectDisplayMode(mode)
    if dataset and mode == CanvasObjectDisplayMode.SELECTED_IMAGES:
        raise ValueError("Dataset display supports only all/current_image.")
    previous = (
        controller.dataset_object_display_mode
        if dataset
        else controller.object_display_mode
    )
    if mode == previous:
        return False
    _reset_scope_interaction(controller)
    if dataset:
        controller._dataset_object_display_mode = mode
    else:
        controller._object_display_mode = mode
    drop_incompatible_selection(controller)
    controller.update_view()
    if dataset:
        controller.dataset_object_display_mode_changed.emit(mode.value)
    else:
        controller.object_display_mode_changed.emit(mode.value)
    return True


def _reset_scope_interaction(controller: CanvasController) -> None:
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )

    cancel_selection_translation(controller)
    controller.cancel_object_marquee(reason="object_display_mode_changed")
    controller.finalize_pending_geometry_edit(trigger="object_display_mode_changed")
    for child in (
        controller.element_controller,
        controller.feature_controller,
        controller.edge_controller,
    ):
        child.reset_state()


def set_selected_image_ranges(controller: CanvasController, ranges) -> bool:
    """Project the Capture selection; never own or mutate timeline selection."""
    grouped = {}
    for span in ranges:
        grouped.setdefault(span.source_ref, set()).add((span.start_ordinal, span.end_ordinal))
    grouped = {key: tuple(sorted(value)) for key, value in grouped.items()}
    if (controller._selected_image_generation == controller._project_generation
            and grouped == controller._selected_image_ranges_by_source):
        return False
    active = controller.object_display_mode == CanvasObjectDisplayMode.SELECTED_IMAGES
    if active:
        _reset_scope_interaction(controller)
    controller._selected_image_ranges_by_source = grouped
    controller._selected_image_generation = controller._project_generation
    if active:
        drop_incompatible_selection(controller)
        controller.update_view()
    controller.selected_images_changed.emit()
    return True


def related_subjects(controller: CanvasController) -> frozenset[tuple[str, str]]:
    """Index explicit relations without inferring links from containment."""
    if (
        controller.object_display_mode != CanvasObjectDisplayMode.ALL
        or controller.dataset_object_display_mode == CanvasObjectDisplayMode.ALL
    ):
        return frozenset()
    stores = {
        SelectionSubjectKind.ELEMENT: controller.elements_cache,
        SelectionSubjectKind.FEATURE: controller.features_cache,
    }
    result = set()
    from screen_selector.selector.domain.dataset_relations import visual_endpoint

    for edge in controller.edges_map.values():
        endpoints = (edge.source, edge.target)
        if not all(
            endpoint.kind == "dataset_model"
            or endpoint.id in stores.get(endpoint.kind, {})
            for endpoint in endpoints
        ):
            continue
        result.update(
            endpoint.ref for endpoint in endpoints if endpoint.kind != "dataset_model"
        )
        for role in ("source", "target"):
            anchor = visual_endpoint(
                edge, role, controller.elements_cache, controller.features_cache
            )
            if anchor is not None:
                result.add(anchor.ref)
    return frozenset(result)


class _PassRelatedSubjects(frozenset):
    """Relation index of one synchronous pass with its resolved source token."""

    __slots__ = ("source_token",)


def _comparable_source_token(value: object) -> str:
    token = str(value or "").strip()
    return token[7:] if token.lower().startswith("sha256:") else token


_UNRESOLVED = object()


def _current_source_token(controller: CanvasController) -> str | None:
    if controller.image_source is None:
        return None
    return _comparable_source_token(controller.geometry_source_revision_token())


def _current_frame_ref(controller: CanvasController) -> str:
    return str(getattr(controller.image_source, "frame_ref", "") or "")


def pass_related_subjects(controller: CanvasController) -> frozenset[tuple[str, str]]:
    """Prepare the relation index of one synchronous visibility pass.

    The source cannot change inside the pass, so its token is resolved at most
    once instead of once per object. The result is not retained between passes.
    """
    related = _PassRelatedSubjects(related_subjects(controller))
    related.source_token = _UNRESOLVED
    return related


_matches_filter = None


def matches_current_source(
    controller: CanvasController,
    item: object,
    *,
    related: frozenset[tuple[str, str]] | None = None,
) -> bool:
    global _matches_filter
    if _matches_filter is None:
        # Resolved lazily (import cycle), but not once per object of a pass.
        from screen_selector.selector.ui.canvas.interaction.visibility import (
            matches_filter,
        )

        _matches_filter = matches_filter

    if not _matches_filter(controller, item):
        return False
    object_mode = controller.object_display_mode
    dataset_mode = controller.dataset_object_display_mode
    if (object_mode == CanvasObjectDisplayMode.ALL
            and dataset_mode == CanvasObjectDisplayMode.ALL):
        return True
    owner = None
    if object_mode == dataset_mode:
        # Both scopes agree, so the dataset role cannot change the outcome.
        dataset = False
        mode = object_mode
    else:
        owner = controller.elements_cache.get(getattr(item, "owner_element_id", ""))
        dataset = is_dataset_area(item) or (owner is not None and is_dataset_area(owner))
        mode = dataset_mode if dataset else object_mode
    if mode == CanvasObjectDisplayMode.ALL:
        return True
    properties = getattr(item, "properties", {}) or {}
    if mode == CanvasObjectDisplayMode.SELECTED_IMAGES:
        frame_ref = str(properties.get("geometry_source_frame_ref") or "").strip()
        source_ref, separator, ordinal = frame_ref.rpartition(":")
        if not separator or not ordinal.isdecimal():
            return False
        return any(
            start <= int(ordinal) <= end
            for start, end in controller.selected_image_ranges_by_source.get(source_ref, ())
        )
    if dataset and object_mode == CanvasObjectDisplayMode.ALL:
        linked = related if related is not None else related_subjects(controller)
        kind = (
            SelectionSubjectKind.FEATURE
            if isinstance(item, ImagePrimitiveFeature)
            else SelectionSubjectKind.ELEMENT
        )
        if (kind.value, item.id) in linked or (
            owner is not None
            and (SelectionSubjectKind.ELEMENT.value, owner.id) in linked
        ):
            return True
    if type(related) is _PassRelatedSubjects:
        source_token = related.source_token
        if source_token is _UNRESOLVED:
            source_token = related.source_token = _current_source_token(controller)
    else:
        source_token = _current_source_token(controller)
    if not source_token:
        return False
    object_token = _comparable_source_token(
        properties.get("geometry_source_revision")
        or getattr(getattr(item, "geometry", None), "source_revision", "")
    )
    if object_token and object_token == source_token:
        return True
    # Same rule as ``availability.source_affinity``: the Capture frame itself.
    frame_ref = _current_frame_ref(controller)
    return bool(frame_ref) and properties.get("geometry_source_frame_ref") == frame_ref


def pass_source_matcher(controller: CanvasController, related):
    """Predicate of one synchronous pass with the verdicts of ``matches_current_source``.

    A pass over a large project spent most of its time re-reading, for every
    object, conditions that cannot change inside the pass: the isolation, the
    object filter, both display scopes and the source token. The ordinary
    "objects of the current image" scope reads them once here. Every other
    configuration keeps the general per-object check.
    """

    def general(item: object) -> bool:
        return matches_current_source(controller, item, related=related)

    state = getattr(controller, "frame_action_state", None)
    if state is not None and state.isolated:
        return general
    policy = getattr(controller, "object_filter", None)
    if policy is not None and (
        policy.role or policy.dataset_id or policy.class_id or policy.cv_state
    ):
        return general
    object_mode = controller.object_display_mode
    if (
        object_mode != CanvasObjectDisplayMode.CURRENT_IMAGE
        or object_mode != controller.dataset_object_display_mode
    ):
        return general
    if type(related) is _PassRelatedSubjects:
        source_token = related.source_token
        if source_token is _UNRESOLVED:
            source_token = related.source_token = _current_source_token(controller)
    else:
        source_token = _current_source_token(controller)
    if not source_token:
        return lambda _item: False
    frame_ref = _current_frame_ref(controller)

    def on_current_image(item: object) -> bool:
        properties = getattr(item, "properties", None) or {}
        revision = properties.get("geometry_source_revision") or getattr(
            getattr(item, "geometry", None), "source_revision", ""
        )
        if revision and _comparable_source_token(revision) == source_token:
            return True
        return bool(frame_ref) and properties.get("geometry_source_frame_ref") == frame_ref

    # Two property reads per object: cheaper than any geometric preflight, and
    # it rejects every object of the other frames of a large project.
    on_current_image.rejects_other_sources_cheaply = True
    return on_current_image


def drop_incompatible_selection(controller: CanvasController) -> bool:
    from screen_selector.selector.ui.canvas.adapters.visibility import (
        feature_matches_for_frames,
        visible_edges_for_frames,
        visible_frame_maps,
    )

    # One pass answers every question below; each separate query used to
    # filter the complete project again on every source switch.
    frames = visible_frame_maps(controller)
    visible_elements = set(frames.elements)
    visible_features = set(frames.features)
    valid_ids = {
        SelectionSubjectKind.ELEMENT: visible_elements,
        SelectionSubjectKind.FEATURE: visible_features,
        SelectionSubjectKind.EDGE: {
            str(edge.id) for edge in visible_edges_for_frames(controller, frames)
        },
    }
    active = controller.selection_subject
    changed = False
    if active.kind in valid_ids and active.id not in valid_ids[active.kind]:
        controller.set_selection_subject(SelectionSubject.none())
        changed = True
    selected_elements = [
        subject.id
        for subject in controller.selection_set
        if subject.kind == SelectionSubjectKind.ELEMENT
        and subject.id in visible_elements
    ]
    selected_features = [
        subject.id
        for subject in controller.selection_set
        if subject.kind == SelectionSubjectKind.FEATURE
        and subject.id in visible_features
    ]
    if len(selected_elements) + len(selected_features) != len(controller.selection_set):
        controller.set_selection_set(
            element_ids=selected_elements,
            feature_ids=selected_features,
            reason="source-affinity-changed",
        )
        changed = True
    if controller.last_roi_element_id not in visible_elements:
        controller.last_roi_element_id = None
    if controller.hover_element_id not in visible_elements:
        controller.hover_element_id = None
    if controller.hover_feature_id not in visible_features:
        controller.hover_feature_id = None
    if controller.selected_feature_match_id not in feature_matches_for_frames(
        controller.feature_matches_cache, frames
    ):
        controller.selected_feature_match_id = None
    return changed
