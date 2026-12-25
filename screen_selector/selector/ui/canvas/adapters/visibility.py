"""Prepare visibility once per synchronous Canvas query or render pass.

The maps borrow canonical objects on the GUI thread. They are not a persistent
cache: a new pass observes source switches, filters, edits and relation changes.
"""

from dataclasses import dataclass
from typing import Callable

from screen_selector.selector.application.mode_feature_profiles import (
    feature_profile_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.ui.canvas.actions.object_display import (
    pass_related_subjects,
)


@dataclass(frozen=True, slots=True)
class VisibleFrameMaps:
    elements: dict
    features: dict

    def includes_endpoint(self, endpoint) -> bool:
        if endpoint.kind == "dataset_model":
            return True
        if endpoint.kind == SelectionSubjectKind.ELEMENT:
            return endpoint.id in self.elements
        if endpoint.kind == SelectionSubjectKind.FEATURE:
            return endpoint.id in self.features
        return False


def _pass_matcher(controller, related):
    """The owner's predicate for this pass; hosts without one answer per object."""
    factory = getattr(controller, "_selector_pass_matcher", None)
    if callable(factory):
        return factory(related)
    return lambda item: controller._selector_object_matches_current_source(item, related=related)


def _visible_items(controller, items, hidden, related, candidate_filter=None) -> dict:
    matches = _pass_matcher(controller, related)
    if candidate_filter is None:
        return {
            identifier: item
            for identifier, item in items.items()
            if identifier not in hidden and matches(item)
        }
    if getattr(matches, "rejects_other_sources_cheaply", False):
        # "Objects of the current image": the source check is two property
        # reads and rejects every other frame of the project, so the geometric
        # preflight runs on the shown frame only (about 2000 -> 120 objects).
        return {
            identifier: item
            for identifier, item in items.items()
            if identifier not in hidden and matches(item) and candidate_filter(item)
        }
    # The general check may read CV state or filters per object; the cheap
    # geometric preflight keeps it away from distant objects.
    return {
        identifier: item
        for identifier, item in items.items()
        if identifier not in hidden and candidate_filter(item) and matches(item)
    }


def _visible_features(controller, related, candidate_filter=None) -> dict:
    if not feature_profile_for_owner(
        controller,
        context="CanvasController.visible_features_map",
    ).allows(SelectorCapability.FEATURE_VIEW):
        return {}
    return _visible_items(
        controller, controller.features_cache, controller.hidden_feature_ids, related,
        candidate_filter,
    )


def visible_frame_maps(
    controller, *, prune: bool = True, candidate_filter: Callable[[object], bool] | None = None,
) -> VisibleFrameMaps:
    if prune:
        controller._prune_hidden_element_ids()
        controller._prune_canvas_object_state()
    related = pass_related_subjects(controller)
    return VisibleFrameMaps(
        _visible_items(
            controller,
            controller.elements_cache,
            controller.hidden_element_ids,
            related,
            candidate_filter,
        ),
        _visible_features(controller, related, candidate_filter),
    )


def visible_elements_map(controller) -> dict:
    controller._prune_hidden_element_ids()
    return _visible_items(
        controller,
        controller.elements_cache,
        controller.hidden_element_ids,
        pass_related_subjects(controller),
    )


def visible_features_map(controller) -> dict:
    controller._prune_canvas_object_state()
    return _visible_features(controller, pass_related_subjects(controller))


def is_element_visible(controller, element_id: str | None) -> bool:
    if not element_id:
        return False
    controller._prune_hidden_element_ids()
    identifier = str(element_id)
    element = controller.elements_cache.get(identifier)
    return (
        element is not None
        and identifier not in controller.hidden_element_ids
        and controller._selector_object_matches_current_source(element)
    )


def is_feature_visible(controller, feature_id: str | None) -> bool:
    if not feature_id or not feature_profile_for_owner(
        controller,
        context="CanvasController.is_feature_visible",
    ).allows(SelectorCapability.FEATURE_VIEW):
        return False
    controller._prune_canvas_object_state()
    identifier = str(feature_id)
    feature = controller.features_cache.get(identifier)
    return (
        feature is not None
        and identifier not in controller.hidden_feature_ids
        and controller._selector_object_matches_current_source(feature)
    )


def feature_owner_edges(controller, frames: VisibleFrameMaps) -> list[Edge]:
    result = []
    for feature_id, feature in frames.features.items():
        identifier = str(getattr(feature, "id", "") or feature_id or "").strip()
        owner_id = str(getattr(feature, "owner_element_id", "") or "").strip()
        if not identifier or owner_id not in frames.elements:
            continue
        edge_id = f"feature_owner:{owner_id}:{identifier}"
        if edge_id in controller.hidden_edge_ids:
            continue
        result.append(
            Edge(
                EdgeEndpoint.element(owner_id),
                EdgeEndpoint.feature(identifier),
                id=edge_id,
                edge_type=EdgeType.ASSOCIATION,
                description="feature owner",
                properties={
                    "system_relation": "feature_owner",
                    "edge_kind": "owns_feature",
                    "transient": True,
                },
            )
        )
    return result


def visible_edges_for_frames(controller, frames: VisibleFrameMaps) -> list[Edge]:
    return [
        edge
        for edge in controller.edges_map.values()
        if str(getattr(edge, "id", "") or "") not in controller.hidden_edge_ids
        and frames.includes_endpoint(edge.source)
        and frames.includes_endpoint(edge.target)
    ] + feature_owner_edges(controller, frames)


def visible_edges_list(controller) -> list[Edge]:
    return visible_edges_for_frames(controller, visible_frame_maps(controller))


def feature_matches_for_frames(matches, frames: VisibleFrameMaps) -> dict:
    return {
        identifier: match
        for identifier, match in matches.items()
        if str(getattr(match, "feature_id", "") or "") in frames.features
    }


def visible_feature_matches_map(controller) -> dict:
    return feature_matches_for_frames(
        controller.feature_matches_cache,
        VisibleFrameMaps({}, visible_features_map(controller)),
    )
