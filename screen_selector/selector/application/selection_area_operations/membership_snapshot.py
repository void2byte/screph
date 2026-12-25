"""Membership snapshot.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import Edge, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaMembershipPreview,
)

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService


def capture_membership_state(
    service: SelectionAreaService,
    preview: SelectionAreaMembershipPreview,
) -> dict[str, object]:
    hierarchy_child_ids = {
        str(child_id or "")
        for child_id, _previous_id, _target_id in preview.element_changes
    }
    element_ids = set(hierarchy_child_ids)
    for _child_id, previous_id, target_id in preview.element_changes:
        element_ids.update(
            item for item in (str(previous_id or ""), str(target_id or "")) if item
        )
    feature_ids = {
        str(feature_id or "")
        for feature_id, _previous_id, _target_id in preview.feature_changes
    }
    graph = getattr(service.graph_manager, "graph", None)
    edge_objects = getattr(service.graph_manager, "edge_objects", None)
    return {
        "hierarchy_child_ids": tuple(sorted(hierarchy_child_ids)),
        "elements": {
            element_id: (
                str(element.parent_id or ""),
                tuple(str(item) for item in element.children_ids or ()),
            )
            for element_id, element in service.elements_map.items()
            if element_id in element_ids
        },
        "edges": {
            edge_id: deepcopy(edge)
            for edge_id, edge in dict(edge_objects or {}).items()
            if isinstance(edge, Edge)
            and edge.edge_type == EdgeType.HIERARCHY
            and edge.target.id in hierarchy_child_ids
        },
        "graph_edges": tuple(
            (
                str(source_id),
                str(target_id),
                deepcopy(dict(attributes or {})),
            )
            for source_id, target_id, attributes in (
                graph.edges(data=True) if graph is not None else ()
            )
            if str(target_id or "") in hierarchy_child_ids
        ),
        "features": {
            feature_id: (
                str(feature.owner_element_id or ""),
                deepcopy(dict(feature.properties or {})),
                str(feature.updated_at or ""),
            )
            for feature_id, feature in service.features_map.items()
            if isinstance(feature, ImagePrimitiveFeature) and feature_id in feature_ids
        },
    }


def restore_membership_state(
    service: SelectionAreaService, snapshot: dict[str, object]
) -> None:
    element_state = dict(snapshot.get("elements") or {})
    for element_id, (parent_id, child_ids) in element_state.items():
        element = service.elements_map.get(element_id)
        if not isinstance(element, ScreenElement):
            raise RuntimeError(
                f"Selection Area rollback element disappeared: {element_id}"
            )
        element.parent_id = str(parent_id or "") or None
        element.children_ids = list(child_ids)
    hierarchy_child_ids = set(snapshot.get("hierarchy_child_ids") or ())
    edge_objects = getattr(service.graph_manager, "edge_objects", None)
    if isinstance(edge_objects, dict):
        for edge_id, edge in tuple(edge_objects.items()):
            if (
                isinstance(edge, Edge)
                and edge.edge_type == EdgeType.HIERARCHY
                and edge.target.id in hierarchy_child_ids
            ):
                edge_objects.pop(edge_id, None)
        edge_objects.update(deepcopy(dict(snapshot.get("edges") or {})))
    graph = getattr(service.graph_manager, "graph", None)
    if graph is not None:
        for source_id, target_id in tuple(graph.edges()):
            if str(target_id or "") in hierarchy_child_ids:
                graph.remove_edge(source_id, target_id)
        for source_id, target_id, attributes in tuple(
            snapshot.get("graph_edges") or ()
        ):
            graph.add_edge(
                source_id,
                target_id,
                **deepcopy(dict(attributes or {})),
            )
    feature_state = dict(snapshot.get("features") or {})
    for feature_id, state in feature_state.items():
        feature = service.features_map.get(feature_id)
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        owner_id, properties, updated_at = state
        feature.owner_element_id = str(owner_id or "")
        feature.properties = deepcopy(dict(properties or {}))
        feature.updated_at = str(updated_at or "")


def descendant_element_ids(service: SelectionAreaService, area_id: str) -> list[str]:
    result: list[str] = []
    queue = list(getattr(service.elements_map.get(area_id), "children_ids", []) or [])
    seen: set[str] = set()
    while queue:
        child_id = str(queue.pop(0) or "")
        if not child_id or child_id in seen or child_id == area_id:
            continue
        seen.add(child_id)
        child = service.elements_map.get(child_id)
        if not isinstance(child, ScreenElement):
            continue
        result.append(child_id)
        queue.extend(list(getattr(child, "children_ids", []) or []))
    return result


def is_descendant_of_area(
    service: SelectionAreaService, element_id: str, area_id: str
) -> bool:
    return str(element_id or "") in set(service._descendant_element_ids(area_id))


def is_ancestor_of_area(
    service: SelectionAreaService, element_id: str, area_id: str
) -> bool:
    current = service.elements_map.get(str(area_id or ""))
    seen: set[str] = set()
    while isinstance(current, ScreenElement) and current.parent_id:
        parent_id = str(current.parent_id or "")
        if parent_id in seen:
            return True
        if parent_id == str(element_id or ""):
            return True
        seen.add(parent_id)
        current = service.elements_map.get(parent_id)
    return False
