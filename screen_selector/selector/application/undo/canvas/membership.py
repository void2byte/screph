"""Canvas history: membership."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from dataclasses import dataclass
from screen_selector.selector.domain.models import Edge, EdgeType
from ..project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from .support import _preparation_canvas, _values_equal


@dataclass(frozen=True, slots=True)
class _SelectionAreaMembershipElementState:
    element_id: str
    parent_id: str
    children_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _SelectionAreaMembershipFeatureState:
    feature_id: str
    owner_element_id: str
    owner_assignment_present: bool
    owner_assignment: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class _SelectionAreaMembershipState:
    element_ids: tuple[str, ...]
    hierarchy_child_ids: tuple[str, ...]
    feature_ids: tuple[str, ...]
    elements: tuple[_SelectionAreaMembershipElementState, ...]
    features: tuple[_SelectionAreaMembershipFeatureState, ...]
    hierarchy_edges: tuple[tuple[str, Edge], ...]
    graph_edges: tuple[tuple[str, str, dict[str, object]], ...]


class SelectionAreaMembershipProjectCommand(ProjectCommand):
    """Bounded parent/owner/edge delta for one explicit membership Apply."""

    def __init__(
        self,
        controller,
        *,
        before: _SelectionAreaMembershipState,
        after: _SelectionAreaMembershipState,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        if not isinstance(before, _SelectionAreaMembershipState) or not isinstance(
            after,
            _SelectionAreaMembershipState,
        ):
            raise TypeError("selection-area membership delta is invalid")
        participant_keys = (
            before.element_ids,
            before.hierarchy_child_ids,
            before.feature_ids,
        )
        if participant_keys != (
            after.element_ids,
            after.hierarchy_child_ids,
            after.feature_ids,
        ):
            raise ValueError(
                "selection-area membership delta participants do not match"
            )
        affected = [
            SubjectRef("element", element_id) for element_id in before.element_ids
        ]
        affected.extend(
            SubjectRef("feature", feature_id) for feature_id in before.feature_ids
        )
        edge_ids = {edge_id for edge_id, _edge in before.hierarchy_edges} | {
            edge_id for edge_id, _edge in after.hierarchy_edges
        }
        affected.extend(SubjectRef("edge", edge_id) for edge_id in sorted(edge_ids))
        estimated_bytes = 256 + len(repr((before, after)).encode("utf-8", "replace"))
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=tuple(affected),
                estimated_bytes=estimated_bytes,
            )
        )
        self._controller = controller
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._skip_first_redo = bool(already_applied)
        self._rollback_state: _SelectionAreaMembershipState | None = None

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_selection_area_membership_state(
            projected,
            element_ids=expected.element_ids,
            hierarchy_child_ids=expected.hierarchy_child_ids,
            feature_ids=expected.feature_ids,
        )
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Selection Area membership changed outside project history"
            )
        self._rollback_state = current
        projected.stage_membership(
            self._after if direction is TransitionDirection.REDO else self._before
        )
        return current

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._rollback_state = None
            return
        target = self._after if direction is TransitionDirection.REDO else self._before
        _restore_selection_area_membership_state(self._controller, target)
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_state is not None:
            _restore_selection_area_membership_state(
                self._controller,
                self._rollback_state,
            )
        self._rollback_state = None


@dataclass(frozen=True, slots=True)
class SelectionAreaMembershipDeltaBoundary:
    """Opaque bounded state for one frozen membership preview."""

    owner_token: object
    before: _SelectionAreaMembershipState


def _capture_selection_area_membership_state(
    controller,
    *,
    element_ids,
    hierarchy_child_ids,
    feature_ids,
) -> _SelectionAreaMembershipState:
    normalized_element_ids = tuple(
        sorted({str(item or "").strip() for item in element_ids or ()} - {""})
    )
    normalized_child_ids = tuple(
        sorted({str(item or "").strip() for item in hierarchy_child_ids or ()} - {""})
    )
    normalized_feature_ids = tuple(
        sorted({str(item or "").strip() for item in feature_ids or ()} - {""})
    )
    elements = getattr(controller, "elements_cache", None)
    features = getattr(controller, "features_cache", None)
    graph_manager = getattr(controller, "graph_manager", None)
    edge_objects = getattr(graph_manager, "edge_objects", None)
    graph = getattr(graph_manager, "graph", None)
    if not isinstance(elements, Mapping) or not isinstance(features, Mapping):
        raise TransitionPreparationError(
            "Selection Area membership participants are unavailable"
        )
    if not isinstance(edge_objects, Mapping) or graph is None:
        raise TransitionPreparationError(
            "Selection Area hierarchy participants are unavailable"
        )

    element_states = []
    for element_id in normalized_element_ids:
        element = elements.get(element_id)
        if element is None:
            raise TransitionPreparationError(
                f"Selection Area element participant is missing: {element_id}"
            )
        element_states.append(
            _SelectionAreaMembershipElementState(
                element_id=element_id,
                parent_id=str(getattr(element, "parent_id", "") or ""),
                children_ids=tuple(
                    str(item or "")
                    for item in (getattr(element, "children_ids", ()) or ())
                ),
            )
        )

    feature_states = []
    for feature_id in normalized_feature_ids:
        feature = features.get(feature_id)
        if feature is None:
            raise TransitionPreparationError(
                f"Selection Area feature participant is missing: {feature_id}"
            )
        properties = getattr(feature, "properties", None)
        if not isinstance(properties, Mapping):
            properties = {}
        feature_states.append(
            _SelectionAreaMembershipFeatureState(
                feature_id=feature_id,
                owner_element_id=str(getattr(feature, "owner_element_id", "") or ""),
                owner_assignment_present="owner_assignment" in properties,
                owner_assignment=str(properties.get("owner_assignment") or ""),
                updated_at=str(getattr(feature, "updated_at", "") or ""),
            )
        )

    child_id_set = set(normalized_child_ids)
    hierarchy_edges = []
    for raw_edge_id, edge in edge_objects.items():
        if not isinstance(edge, Edge) or edge.edge_type != EdgeType.HIERARCHY:
            continue
        if str(edge.target.id or "") not in child_id_set:
            continue
        hierarchy_edges.append((str(raw_edge_id), deepcopy(edge)))
    hierarchy_edges.sort(key=lambda item: item[0])

    graph_edges = []
    for source_id, target_id, attributes in graph.edges(data=True):
        if str(target_id or "") not in child_id_set:
            continue
        graph_edges.append(
            (
                str(source_id),
                str(target_id),
                deepcopy(dict(attributes or {})),
            )
        )
    graph_edges.sort(key=lambda item: (item[0], item[1], repr(item[2])))
    return _SelectionAreaMembershipState(
        element_ids=normalized_element_ids,
        hierarchy_child_ids=normalized_child_ids,
        feature_ids=normalized_feature_ids,
        elements=tuple(element_states),
        features=tuple(feature_states),
        hierarchy_edges=tuple(hierarchy_edges),
        graph_edges=tuple(graph_edges),
    )


def _restore_selection_area_membership_state(
    controller,
    state: _SelectionAreaMembershipState,
) -> None:
    if not isinstance(state, _SelectionAreaMembershipState):
        raise TypeError("Selection Area membership state is invalid")
    elements = getattr(controller, "elements_cache", None)
    features = getattr(controller, "features_cache", None)
    graph_manager = getattr(controller, "graph_manager", None)
    edge_objects = getattr(graph_manager, "edge_objects", None)
    graph = getattr(graph_manager, "graph", None)
    if not isinstance(elements, Mapping) or not isinstance(features, Mapping):
        raise RuntimeError("Selection Area membership participants disappeared")
    if not isinstance(edge_objects, dict) or graph is None:
        raise RuntimeError("Selection Area hierarchy participants disappeared")

    for element_state in state.elements:
        if elements.get(element_state.element_id) is None:
            raise RuntimeError(
                "Selection Area element participant disappeared: "
                + element_state.element_id
            )
    for feature_state in state.features:
        if features.get(feature_state.feature_id) is None:
            raise RuntimeError(
                "Selection Area feature participant disappeared: "
                + feature_state.feature_id
            )
    for source_id, target_id, _attributes in state.graph_edges:
        if not graph.has_node(source_id) or not graph.has_node(target_id):
            raise RuntimeError(
                f"Selection Area hierarchy endpoint disappeared: {source_id}->{target_id}"
            )

    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        for element_state in state.elements:
            element = elements[element_state.element_id]
            element.parent_id = element_state.parent_id or None
            element.children_ids = list(element_state.children_ids)

        for feature_state in state.features:
            feature = features[feature_state.feature_id]
            feature.owner_element_id = feature_state.owner_element_id
            properties = dict(getattr(feature, "properties", {}) or {})
            if feature_state.owner_assignment_present:
                properties["owner_assignment"] = feature_state.owner_assignment
            else:
                properties.pop("owner_assignment", None)
            feature.properties = properties
            feature.updated_at = feature_state.updated_at

        child_id_set = set(state.hierarchy_child_ids)
        for edge_id, edge in tuple(edge_objects.items()):
            if (
                isinstance(edge, Edge)
                and edge.edge_type == EdgeType.HIERARCHY
                and str(edge.target.id or "") in child_id_set
            ):
                edge_objects.pop(edge_id, None)
        for edge_id, edge in state.hierarchy_edges:
            edge_objects[edge_id] = deepcopy(edge)

        controller_edges = getattr(controller, "edges_map", None)
        if isinstance(controller_edges, dict) and controller_edges is not edge_objects:
            for edge_id, edge in tuple(controller_edges.items()):
                if (
                    isinstance(edge, Edge)
                    and edge.edge_type == EdgeType.HIERARCHY
                    and str(edge.target.id or "") in child_id_set
                ):
                    controller_edges.pop(edge_id, None)
            for edge_id, edge in state.hierarchy_edges:
                controller_edges[edge_id] = deepcopy(edge)

        for source_id, target_id in tuple(graph.edges()):
            if str(target_id or "") in child_id_set:
                graph.remove_edge(source_id, target_id)
        for source_id, target_id, attributes in state.graph_edges:
            graph.add_edge(source_id, target_id, **deepcopy(attributes))

        update_view = getattr(controller, "update_view", None)
        if not callable(update_view):
            raise RuntimeError("Canvas update participant is unavailable")
        update_view()
        for signal_name in (
            "elements_changed_signal",
            "features_changed_signal",
            "edges_changed_signal",
        ):
            signal = getattr(controller, signal_name, None)
            emit = getattr(signal, "emit", None)
            if callable(emit):
                emit()
    finally:
        controller._history_replaying = previous_replaying
