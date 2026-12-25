"""Membership index.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.geometry import GeometryBounds
from screen_selector.selector.domain.models import Edge, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaPolicyError,
    area_sort_key,
    is_selection_area,
    is_structural_selection_area,
    selection_area_contains_element,
    selection_area_contains_feature,
    selection_area_membership_policy,
)

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService

import logging

logger = logging.getLogger(
    "screen_selector.selector.application.selection_area_service"
)

from .geometry import _feature_rect_for_union


def areas(service: SelectionAreaService) -> list[ScreenElement]:
    return [
        element
        for element in service.elements_map.values()
        if isinstance(element, ScreenElement)
        and is_structural_selection_area(element)
        and not is_dataset_area(element)
    ]


def membership_state_signature(service: SelectionAreaService, area_id: str) -> str:
    """Return a cheap revision fence for a transient preview/apply pair."""

    state: list[tuple[object, ...]] = [("area_id", str(area_id or ""))]
    for element_id, element in sorted(service.elements_map.items()):
        if not isinstance(element, ScreenElement):
            continue
        props = getattr(element, "properties", {}) or {}
        state.append(
            (
                "element",
                str(element_id),
                element.geometry_v1.content_hash,
                str(element.parent_id or ""),
                tuple(str(item or "") for item in element.children_ids or []),
                str(props.get("semantic_role") or ""),
                repr(props.get("selection_area")),
                is_dataset_area(element),
                bool(props.get("membership_locked")),
            )
        )
    for feature_id, feature in sorted(service.features_map.items()):
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        props = getattr(feature, "properties", {}) or {}
        geometry = getattr(feature, "geometry", None)
        geometry_v1 = getattr(geometry, "geometry_v1", None)
        state.append(
            (
                "feature",
                str(feature_id),
                (
                    geometry_v1.content_hash
                    if geometry_v1 is not None
                    else repr(getattr(feature, "geometry", None))
                ),
                repr(getattr(feature, "point", None)),
                repr(getattr(feature, "target_point", None)),
                str(feature.owner_element_id or ""),
                str(props.get("owner_assignment") or ""),
                props.get("geometry_stroke_width_px"),
                bool(props.get("membership_locked")),
            )
        )
    return hashlib.sha256(repr(state).encode("utf-8")).hexdigest()


def membership_candidate_index(
    service: SelectionAreaService,
    areas: Sequence[ScreenElement],
) -> tuple[
    dict[str, tuple[ScreenElement, ...]],
    dict[str, tuple[ScreenElement, ...]],
    dict[tuple[str, str, str], str],
    int,
    list[float],
]:
    """Run one bounds broad phase and exact predicates for viable pairs."""

    element_candidates: dict[str, list[ScreenElement]] = {}
    feature_candidates: dict[str, list[ScreenElement]] = {}
    predicate_issues: dict[tuple[str, str, str], str] = {}
    broad_phase_candidate_count = 0
    exact_timings_ms: list[float] = []
    area_policies: dict[str, object] = {}

    for area in areas:
        try:
            area_policies[area.id] = selection_area_membership_policy(area)
        except SelectionAreaPolicyError as exc:
            predicate_issues[("area", area.id, area.id)] = exc.code

    for element_id, element in sorted(service.elements_map.items()):
        if not isinstance(element, ScreenElement) or is_dataset_area(element):
            continue
        for area in areas:
            policy = area_policies.get(area.id)
            if policy is None or area.id == element.id:
                continue
            if not policy.collect_elements:
                continue
            if is_selection_area(element):
                if not is_structural_selection_area(element):
                    continue
                if not policy.allow_nested_areas:
                    continue
            bounds_match = area.geometry_v1.bounds.contains(element.geometry_v1.bounds)
            currently_attached = str(element.parent_id or "") == area.id
            if not bounds_match and not currently_attached:
                continue
            broad_phase_candidate_count += 1
            predicate_started = time.perf_counter()
            try:
                contained = selection_area_contains_element(area, element)
            except SelectionAreaPolicyError as exc:
                predicate_issues[("element", element_id, area.id)] = exc.code
                contained = False
            finally:
                exact_timings_ms.append(
                    (time.perf_counter() - predicate_started) * 1000.0
                )
            if contained:
                element_candidates.setdefault(element_id, []).append(area)

    for feature_id, feature in sorted(service.features_map.items()):
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        feature_rect = _feature_rect_for_union(feature)
        feature_bounds = (
            GeometryBounds.from_xywh(
                feature_rect.x(),
                feature_rect.y(),
                feature_rect.width(),
                feature_rect.height(),
            )
            if feature_rect is not None
            else None
        )
        for area in areas:
            policy = area_policies.get(area.id)
            if policy is None or not policy.collect_features:
                continue
            bounds_match = bool(
                feature_bounds is not None
                and area.geometry_v1.bounds.contains(feature_bounds)
            )
            currently_attached = service._owner_belongs_to_area(
                str(feature.owner_element_id or ""),
                area.id,
            )
            if not bounds_match and not currently_attached:
                continue
            broad_phase_candidate_count += 1
            predicate_started = time.perf_counter()
            try:
                contained = selection_area_contains_feature(area, feature)
            except SelectionAreaPolicyError as exc:
                predicate_issues[("feature", feature_id, area.id)] = exc.code
                contained = False
            finally:
                exact_timings_ms.append(
                    (time.perf_counter() - predicate_started) * 1000.0
                )
            if contained:
                feature_candidates.setdefault(feature_id, []).append(area)

    return (
        {
            subject_id: tuple(candidates)
            for subject_id, candidates in element_candidates.items()
        },
        {
            subject_id: tuple(candidates)
            for subject_id, candidates in feature_candidates.items()
        },
        predicate_issues,
        broad_phase_candidate_count,
        exact_timings_ms,
    )


def nearest_area_for_element(
    service: SelectionAreaService,
    element: ScreenElement,
    candidates: Sequence[ScreenElement],
) -> ScreenElement | None:
    if not candidates:
        return None
    current_parent_id = str(getattr(element, "parent_id", "") or "")
    for area in candidates:
        if area.id == current_parent_id:
            return area
    if len(candidates) == 1:
        return candidates[0]
    if all(
        selection_area_membership_policy(area).route_to_nearest_area
        for area in candidates
    ):
        return sorted(candidates, key=area_sort_key)[0]
    logger.warning(
        "SelectionAreaService: ambiguous area membership for element=%s candidates=%s",
        element.id,
        [area.id for area in candidates],
    )
    return None


def nearest_area_for_feature(
    service: SelectionAreaService,
    feature: ImagePrimitiveFeature,
    candidates: Sequence[ScreenElement],
) -> ScreenElement | None:
    if not candidates:
        return None
    current_owner_id = str(getattr(feature, "owner_element_id", "") or "")
    for area in candidates:
        if service._owner_belongs_to_area(current_owner_id, area.id):
            return area
    if len(candidates) == 1:
        return candidates[0]
    if all(
        selection_area_membership_policy(area).route_to_nearest_area
        for area in candidates
    ):
        return sorted(candidates, key=area_sort_key)[0]
    logger.warning(
        "SelectionAreaService: ambiguous area membership for feature=%s candidates=%s",
        feature.id,
        [area.id for area in candidates],
    )
    return None


def feature_child_owner_index(
    service: SelectionAreaService,
    areas: Sequence[ScreenElement],
    prospective_children_by_parent: Mapping[str, set[str]],
    *,
    exact_timings_ms: list[float],
) -> tuple[
    dict[tuple[str, str], str],
    dict[tuple[str, str], str],
    int,
]:
    """Resolve optional child routing with one bounds-filtered pair scan."""

    owners: dict[tuple[str, str], str] = {}
    issues: dict[tuple[str, str], str] = {}
    broad_phase_candidate_count = 0
    feature_bounds: dict[str, GeometryBounds] = {}
    for feature_id, feature in service.features_map.items():
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        rect = _feature_rect_for_union(feature)
        if rect is None:
            continue
        feature_bounds[feature_id] = GeometryBounds.from_xywh(
            rect.x(),
            rect.y(),
            rect.width(),
            rect.height(),
        )

    for area in areas:
        try:
            policy = selection_area_membership_policy(area)
        except SelectionAreaPolicyError:
            continue
        if not policy.route_features_to_nearest_child:
            continue
        children = [
            service.elements_map.get(str(child_id or ""))
            for child_id in sorted(prospective_children_by_parent.get(area.id, set()))
        ]
        children = [
            child
            for child in children
            if isinstance(child, ScreenElement) and not is_selection_area(child)
        ]
        for feature_id, feature in sorted(service.features_map.items()):
            if not isinstance(feature, ImagePrimitiveFeature):
                continue
            bounds = feature_bounds.get(feature_id)
            if bounds is None:
                continue
            child_candidates: list[ScreenElement] = []
            for child in children:
                if not child.geometry_v1.bounds.contains(bounds):
                    continue
                broad_phase_candidate_count += 1
                predicate_started = time.perf_counter()
                try:
                    contained = selection_area_contains_feature(child, feature)
                except SelectionAreaPolicyError as exc:
                    issues[(area.id, feature_id)] = exc.code
                    contained = False
                finally:
                    exact_timings_ms.append(
                        (time.perf_counter() - predicate_started) * 1000.0
                    )
                if contained:
                    child_candidates.append(child)
            if child_candidates and (area.id, feature_id) not in issues:
                owners[(area.id, feature_id)] = sorted(
                    child_candidates,
                    key=area_sort_key,
                )[0].id
    return owners, issues, broad_phase_candidate_count


def element_membership_edge(
    service: SelectionAreaService,
    parent_id: str,
    child_id: str,
) -> Edge | None:
    if not parent_id:
        return None
    edge_objects = getattr(service.graph_manager, "edge_objects", None)
    if not isinstance(edge_objects, dict):
        return None
    for edge in edge_objects.values():
        if (
            isinstance(edge, Edge)
            and edge.edge_type == EdgeType.HIERARCHY
            and edge.source.id == parent_id
            and edge.target.id == child_id
        ):
            return edge
    return None


def element_membership_is_auto(
    service: SelectionAreaService, parent_id: str, child_id: str
) -> bool:
    edge = service._element_membership_edge(parent_id, child_id)
    return service._membership_edge_is_auto(edge)


def membership_hierarchy_edge_index(
    service: SelectionAreaService,
) -> dict[tuple[str, str], Edge]:
    edge_objects = getattr(service.graph_manager, "edge_objects", None)
    if not isinstance(edge_objects, dict):
        return {}
    return {
        (edge.source.id, edge.target.id): edge
        for edge in edge_objects.values()
        if isinstance(edge, Edge) and edge.edge_type == EdgeType.HIERARCHY
    }


def membership_edge_is_auto(edge: Edge | None) -> bool:
    return bool(
        edge is not None
        and str(dict(edge.properties or {}).get("source") or "")
        == "selection_area_auto_collect"
    )


def owner_belongs_to_area(
    service: SelectionAreaService, owner_id: str, area_id: str
) -> bool:
    normalized_owner = str(owner_id or "")
    normalized_area = str(area_id or "")
    return bool(
        normalized_owner
        and (
            normalized_owner == normalized_area
            or service._is_descendant_of_area(normalized_owner, normalized_area)
        )
    )


def belongs_to_area_in_parent_map(
    subject_id: str,
    area_id: str,
    parent_ids: Mapping[str, str],
) -> bool:
    """Return whether a subject belongs to an area in one frozen final graph."""

    current = str(subject_id or "")
    target = str(area_id or "")
    if not current or not target:
        return False
    seen: set[str] = set()
    while current and current not in seen:
        if current == target:
            return True
        seen.add(current)
        current = str(parent_ids.get(current, "") or "")
    return False
