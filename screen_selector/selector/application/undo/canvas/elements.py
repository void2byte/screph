"""Canvas history: elements."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from dataclasses import dataclass
from screen_selector.selector.domain.models import EdgeEndpoint
from ..project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from .features import (
    _CanvasFeatureState,
    _capture_feature_states,
    _estimate_feature_state_bytes,
    _restore_feature_states,
    _validated_feature_state_map,
)
from .support import _preparation_canvas, _values_equal, _source_remap_snapshots


@dataclass(frozen=True, slots=True)
class _CanvasElementPresence:
    element_id: str
    element: object
    node_attributes: dict[str, object]
    graph_edges: tuple[tuple[str, str, dict[str, object]], ...]
    edge_objects: tuple[tuple[str, object], ...]
    sibling_index: int = 0


@dataclass(frozen=True, slots=True)
class _CanvasElementState:
    element_id: str
    element: object
    node_attributes: dict[str, object]


@dataclass(frozen=True, slots=True)
class _CanvasSelectionState:
    selection_subject: object


class CanvasElementCreationCommand(ProjectCommand):
    """Bounded command for one canonical element creation."""

    def __init__(
        self,
        controller,
        *,
        created: _CanvasElementPresence,
        selection_before: _CanvasSelectionState,
        selection_after: _CanvasSelectionState,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=(SubjectRef("element", created.element_id),),
                estimated_bytes=_estimate_element_presence_bytes(created),
            )
        )
        self._controller = controller
        self._created = deepcopy(created)
        self._selection_before = deepcopy(selection_before)
        self._selection_after = deepcopy(selection_after)
        self._skip_first_redo = bool(already_applied)
        self._rollback_presence: _CanvasElementPresence | None = None
        self._rollback_selection: _CanvasSelectionState | None = None

    def _prepare_source_remap(self, remap_subject):
        return _source_remap_snapshots(self, remap_subject, {
            "_created": lambda state: (state.element,),
        })

    def _prepare_transition(self, direction: TransitionDirection):
        projected = _preparation_canvas(self)
        current = _capture_element_presence(
            projected,
            self._created.element_id,
            allow_missing=True,
        )
        expects_present = direction is TransitionDirection.UNDO or self._skip_first_redo
        if expects_present:
            if current is None or not _values_equal(current, self._created):
                raise TransitionPreparationError(
                    "Canvas element changed outside project history: "
                    + self._created.element_id
                )
        elif current is not None:
            raise TransitionPreparationError(
                "Canvas element id is occupied during redo: " + self._created.element_id
            )
        self._rollback_presence = current
        self._rollback_selection = _capture_selection_state(projected)
        projected.stage_element_presence(
            self._created.element_id,
            self._created if direction is TransitionDirection.REDO else None,
        )
        projected.stage_selection(
            self._selection_after
            if direction is TransitionDirection.REDO
            else self._selection_before
        )
        return current

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._clear_rollback()
            return
        if direction is TransitionDirection.REDO:
            _add_element_presence(self._controller, self._created)
            _restore_selection_state(self._controller, self._selection_after)
        else:
            _remove_element_presence(self._controller, self._created.element_id)
            _restore_selection_state(self._controller, self._selection_before)
        _publish_element_presence_change(self._controller)
        self._clear_rollback()

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        current = _capture_element_presence(
            self._controller,
            self._created.element_id,
            allow_missing=True,
        )
        if current is not None:
            _remove_element_presence(self._controller, self._created.element_id)
        if self._rollback_presence is not None:
            _add_element_presence(self._controller, self._rollback_presence)
        if self._rollback_selection is not None:
            _restore_selection_state(self._controller, self._rollback_selection)
        _publish_element_presence_change(self._controller)
        self._clear_rollback()

    def _clear_rollback(self) -> None:
        self._rollback_presence = None
        self._rollback_selection = None


class CanvasElementDeletionCommand(ProjectCommand):
    """Bounded deletion of an element and features detached from its ownership."""

    def __init__(
        self,
        controller,
        *,
        deleted: _CanvasElementPresence,
        selection_before: _CanvasSelectionState,
        selection_after: _CanvasSelectionState,
        features_before: tuple[_CanvasFeatureState, ...],
        features_after: tuple[_CanvasFeatureState, ...],
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        before_map = _validated_feature_state_map(features_before)
        after_map = _validated_feature_state_map(features_after)
        if set(before_map) != set(after_map):
            raise ValueError("element deletion must preserve the detached feature set")
        affected = [SubjectRef("element", deleted.element_id)]
        affected.extend(
            SubjectRef("feature", feature_id) for feature_id in sorted(before_map)
        )
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=tuple(affected),
                estimated_bytes=(
                    _estimate_element_presence_bytes(deleted)
                    + sum(
                        _estimate_feature_state_bytes(before_map[feature_id])
                        + _estimate_feature_state_bytes(after_map[feature_id])
                        for feature_id in before_map
                    )
                ),
            )
        )
        self._controller = controller
        self._deleted = deepcopy(deleted)
        self._selection_before = deepcopy(selection_before)
        self._selection_after = deepcopy(selection_after)
        self._features_before = before_map
        self._features_after = after_map
        self._skip_first_redo = bool(already_applied)
        self._rollback_presence: _CanvasElementPresence | None = None
        self._rollback_features: dict[str, _CanvasFeatureState] = {}
        self._rollback_selection: _CanvasSelectionState | None = None

    def _prepare_source_remap(self, remap_subject):
        return _source_remap_snapshots(self, remap_subject, {
            "_deleted": lambda state: (state.element,),
            "_features_before": lambda states: (state.feature for state in states.values()),
            "_features_after": lambda states: (state.feature for state in states.values()),
        })

    def _prepare_transition(self, direction: TransitionDirection):
        projected = _preparation_canvas(self)
        current_presence = _capture_element_presence(
            projected,
            self._deleted.element_id,
            allow_missing=True,
        )
        expects_deleted = direction is TransitionDirection.UNDO or self._skip_first_redo
        if expects_deleted:
            if current_presence is not None:
                raise TransitionPreparationError(
                    "Canvas element id is occupied during deletion undo: "
                    + self._deleted.element_id
                )
            expected_features = self._features_after
        else:
            if current_presence is None or not _values_equal(
                current_presence,
                self._deleted,
            ):
                raise TransitionPreparationError(
                    "Canvas element changed outside project history: "
                    + self._deleted.element_id
                )
            expected_features = self._features_before
        current_features = _capture_feature_states(
            projected,
            expected_features,
        )
        mismatched = tuple(
            feature_id
            for feature_id, expected in expected_features.items()
            if not _values_equal(current_features[feature_id], expected)
        )
        if mismatched:
            raise TransitionPreparationError(
                "Canvas features changed outside project history: "
                + ", ".join(mismatched)
            )
        self._rollback_presence = current_presence
        self._rollback_features = current_features
        self._rollback_selection = _capture_selection_state(projected)
        if not (direction is TransitionDirection.REDO and self._skip_first_redo):
            projected.stage_element_presence(
                self._deleted.element_id,
                None if direction is TransitionDirection.REDO else self._deleted,
            )
        projected.stage_features(
            self._features_after
            if direction is TransitionDirection.REDO
            else self._features_before
        )
        projected.stage_selection(
            self._selection_after
            if direction is TransitionDirection.REDO
            else self._selection_before
        )
        return current_presence

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._clear_rollback()
            return
        if direction is TransitionDirection.REDO:
            _remove_element_presence(self._controller, self._deleted.element_id)
            _restore_feature_states(self._controller, self._features_after)
            _restore_selection_state(self._controller, self._selection_after)
        else:
            _add_element_presence(self._controller, self._deleted)
            _restore_feature_states(self._controller, self._features_before)
            _restore_selection_state(self._controller, self._selection_before)
        _publish_element_presence_change(self._controller, features_changed=True)
        self._clear_rollback()

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        current = _capture_element_presence(
            self._controller,
            self._deleted.element_id,
            allow_missing=True,
        )
        if current is not None:
            _remove_element_presence(self._controller, self._deleted.element_id)
        if self._rollback_presence is not None:
            _add_element_presence(self._controller, self._rollback_presence)
        if self._rollback_features:
            _restore_feature_states(self._controller, self._rollback_features)
        if self._rollback_selection is not None:
            _restore_selection_state(self._controller, self._rollback_selection)
        _publish_element_presence_change(self._controller, features_changed=True)
        self._clear_rollback()

    def _clear_rollback(self) -> None:
        self._rollback_presence = None
        self._rollback_features = {}
        self._rollback_selection = None


class CanvasElementStateCommand(ProjectCommand):
    """Bounded replacement of one or more existing canonical elements."""

    def __init__(
        self,
        controller,
        *,
        before: Mapping[str, _CanvasElementState],
        after: Mapping[str, _CanvasElementState],
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        before_map = _validated_element_state_map(before)
        after_map = _validated_element_state_map(after)
        if set(before_map) != set(after_map):
            raise ValueError("element state delta participants do not match")
        if not before_map:
            raise ValueError("element state delta requires at least one element")
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=tuple(
                    SubjectRef("element", item) for item in sorted(before_map)
                ),
                estimated_bytes=sum(
                    192
                    + len(
                        repr((before_map[item], after_map[item])).encode(
                            "utf-8",
                            "replace",
                        )
                    )
                    for item in before_map
                ),
            )
        )
        self._controller = controller
        self._before = before_map
        self._after = after_map
        self._skip_first_redo = bool(already_applied)
        self._rollback_states: dict[str, _CanvasElementState] = {}

    def _prepare_source_remap(self, remap_subject):
        return _source_remap_snapshots(self, remap_subject, {
            "_before": lambda states: (state.element for state in states.values()),
            "_after": lambda states: (state.element for state in states.values()),
        })

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_element_states(projected, expected)
        mismatched = tuple(
            element_id
            for element_id, state in expected.items()
            if not _values_equal(current[element_id], state)
        )
        if mismatched:
            raise TransitionPreparationError(
                "Canvas elements changed outside project history: "
                + ", ".join(mismatched)
            )
        self._rollback_states = current
        projected.stage_elements(
            self._after if direction is TransitionDirection.REDO else self._before
        )
        return current

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._rollback_states = {}
            return
        target = self._after if direction is TransitionDirection.REDO else self._before
        _restore_element_states(self._controller, target)
        self._rollback_states = {}

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_states:
            _restore_element_states(self._controller, self._rollback_states)
        self._rollback_states = {}


def _validated_element_state_map(
    value: Mapping[str, _CanvasElementState],
) -> dict[str, _CanvasElementState]:
    result: dict[str, _CanvasElementState] = {}
    for raw_id, state in dict(value or {}).items():
        element_id = str(raw_id or "").strip()
        if (
            not element_id
            or not isinstance(state, _CanvasElementState)
            or state.element_id != element_id
        ):
            raise TypeError("element delta requires named _CanvasElementState values")
        result[element_id] = deepcopy(state)
    return result


def _capture_element_states(
    controller,
    expected: Mapping[str, object],
) -> dict[str, _CanvasElementState]:
    elements = getattr(controller, "elements_cache", None)
    graph_manager = getattr(controller, "graph_manager", None)
    graph = getattr(graph_manager, "graph", None)
    if not isinstance(elements, Mapping):
        raise TransitionPreparationError("Canvas element participant is unavailable")
    result: dict[str, _CanvasElementState] = {}
    for raw_id in expected:
        element_id = str(raw_id or "").strip()
        element = elements.get(element_id)
        if element is None:
            raise TransitionPreparationError(
                f"Canvas element subject is missing: {element_id}"
            )
        node_attributes: dict[str, object] = {}
        if graph is not None:
            if not graph.has_node(element_id):
                raise TransitionPreparationError(
                    f"Canvas graph node is missing for element: {element_id}"
                )
            node_attributes = {
                str(key): deepcopy(value)
                for key, value in dict(graph.nodes[element_id]).items()
                if key != "data"
            }
        result[element_id] = _CanvasElementState(
            element_id=element_id,
            element=deepcopy(element),
            node_attributes=node_attributes,
        )
    return result


def _restore_element_states(
    controller,
    states: Mapping[str, _CanvasElementState],
) -> None:
    elements = getattr(controller, "elements_cache", None)
    graph_manager = getattr(controller, "graph_manager", None)
    graph_elements = getattr(graph_manager, "elements", None)
    graph = getattr(graph_manager, "graph", None)
    if not isinstance(elements, dict):
        raise RuntimeError("Canvas element participant is unavailable")
    for element_id, state in states.items():
        current = elements.get(element_id)
        if current is None:
            raise RuntimeError(f"Canvas element disappeared: {element_id}")
        restored = deepcopy(state.element)
        current_values = getattr(current, "__dict__", None)
        restored_values = getattr(restored, "__dict__", None)
        if isinstance(current_values, dict) and isinstance(restored_values, dict):
            current_values.clear()
            current_values.update(restored_values)
            restored = current
        elements[element_id] = restored
        if isinstance(graph_elements, dict) and graph_elements is not elements:
            graph_elements[element_id] = restored
        if graph is not None:
            if not graph.has_node(element_id):
                raise RuntimeError(f"Canvas graph node disappeared: {element_id}")
            graph.nodes[element_id].clear()
            graph.nodes[element_id].update(deepcopy(state.node_attributes))
            graph.nodes[element_id]["data"] = restored

    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        update_view = getattr(controller, "update_view", None)
        if not callable(update_view):
            raise RuntimeError("Canvas update participant is unavailable")
        update_view()
        signal = getattr(controller, "elements_changed_signal", None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit()
    finally:
        controller._history_replaying = previous_replaying


def _element_hierarchy_signature(
    state: _CanvasElementState,
) -> tuple[str, tuple[str, ...]]:
    element = state.element
    return (
        str(getattr(element, "parent_id", "") or ""),
        tuple(str(item) for item in (getattr(element, "children_ids", ()) or ())),
    )


def _capture_element_presence(
    controller,
    element_id: str,
    *,
    allow_missing: bool,
) -> _CanvasElementPresence | None:
    normalized = str(element_id or "").strip()
    elements = getattr(controller, "elements_cache", None)
    graph_manager = getattr(controller, "graph_manager", None)
    graph = getattr(graph_manager, "graph", None)
    if not normalized or not isinstance(elements, Mapping) or graph is None:
        raise TransitionPreparationError(
            "Canvas element presence participants are unavailable"
        )
    element = elements.get(normalized)
    if element is None:
        if graph.has_node(normalized):
            raise TransitionPreparationError(
                f"Canvas graph contains an orphan node: {normalized}"
            )
        if allow_missing:
            return None
        raise TransitionPreparationError(
            f"Canvas element presence subject is missing: {normalized}"
        )
    if not graph.has_node(normalized):
        raise TransitionPreparationError(
            f"Canvas graph node is missing for element: {normalized}"
        )
    node_attributes = {
        str(key): deepcopy(value)
        for key, value in dict(graph.nodes[normalized]).items()
        if key != "data"
    }
    graph_edges = []
    for source, target, attributes in graph.edges(data=True):
        if str(source) == normalized or str(target) == normalized:
            graph_edges.append(
                (str(source), str(target), deepcopy(dict(attributes or {})))
            )
    graph_edges.sort(key=lambda item: (item[0], item[1], repr(item[2])))
    edge_objects = []
    endpoint = EdgeEndpoint.element(normalized)
    for edge_id, edge in dict(getattr(graph_manager, "edge_objects", {}) or {}).items():
        if (
            getattr(edge, "source", None) == endpoint
            or getattr(edge, "target", None) == endpoint
        ):
            edge_objects.append((str(edge_id), deepcopy(edge)))
    edge_objects.sort(key=lambda item: item[0])
    parent_id = str(getattr(element, "parent_id", "") or "")
    sibling_index = 0
    if parent_id:
        parent = elements.get(parent_id)
        if parent is None or normalized not in list(
            getattr(parent, "children_ids", []) or []
        ):
            raise TransitionPreparationError(
                f"Canvas parent participant is inconsistent for element: {normalized}"
            )
        sibling_index = list(parent.children_ids).index(normalized)
    for child_id in list(getattr(element, "children_ids", []) or []):
        child = elements.get(str(child_id))
        if child is None or str(getattr(child, "parent_id", "") or "") != normalized:
            raise TransitionPreparationError(
                f"Canvas child participant is inconsistent for element: {normalized}"
            )
    return _CanvasElementPresence(
        element_id=normalized,
        element=deepcopy(element),
        node_attributes=node_attributes,
        graph_edges=tuple(graph_edges),
        edge_objects=tuple(edge_objects),
        sibling_index=sibling_index,
    )


def _remove_element_presence(controller, element_id: str) -> None:
    normalized = str(element_id or "").strip()
    graph_manager = getattr(controller, "graph_manager", None)
    endpoint = EdgeEndpoint.element(normalized)
    incident_ids = tuple(
        edge_id
        for edge_id, edge in getattr(graph_manager, "edge_objects", {}).items()
        if getattr(edge, "source", None) == endpoint
        or getattr(edge, "target", None) == endpoint
    )
    remove = getattr(graph_manager, "remove_element", None)
    if not callable(remove) or not remove(normalized):
        raise RuntimeError(f"Failed to remove Canvas element presence: {normalized}")
    elements = getattr(controller, "elements_cache", None)
    graph_elements = getattr(graph_manager, "elements", None)
    if isinstance(elements, dict) and elements is not graph_elements:
        elements.pop(normalized, None)
    controller_edges = getattr(controller, "edges_map", None)
    if isinstance(controller_edges, dict) and controller_edges is not getattr(
        graph_manager, "edge_objects", None
    ):
        for edge_id in incident_ids:
            controller_edges.pop(edge_id, None)


def _add_element_presence(controller, presence: _CanvasElementPresence) -> None:
    graph_manager = getattr(controller, "graph_manager", None)
    add = getattr(graph_manager, "add_element", None)
    if not callable(add):
        raise RuntimeError("Canvas graph element participant is unavailable")
    element = deepcopy(presence.element)
    reserved = getattr(graph_manager, "_reserved_subject_numeric_ids", None)
    was_reserved = isinstance(reserved, set) and presence.element_id in reserved
    if was_reserved:
        reserved.discard(presence.element_id)
    try:
        added_id = str(add(element) or "")
    except Exception:
        if was_reserved:
            reserved.add(presence.element_id)
        raise
    if added_id != presence.element_id:
        if added_id:
            remover = getattr(graph_manager, "remove_element", None)
            if callable(remover):
                remover(added_id)
        if was_reserved:
            reserved.add(presence.element_id)
        raise RuntimeError(
            f"Canvas element redo allocated {added_id!r}, expected {presence.element_id!r}"
        )
    elements = getattr(controller, "elements_cache", None)
    graph_elements = getattr(graph_manager, "elements", None)
    if isinstance(elements, dict) and elements is not graph_elements:
        elements[presence.element_id] = element
    parent_id = str(getattr(element, "parent_id", "") or "")
    if parent_id:
        parent = getattr(controller, "elements_cache", {}).get(parent_id)
        if parent is None:
            raise RuntimeError(
                f"Canvas parent disappeared during element redo: {parent_id}"
            )
        siblings = [item for item in parent.children_ids if item != presence.element_id]
        siblings.insert(presence.sibling_index, presence.element_id)
        parent.children_ids = siblings
    graph = getattr(graph_manager, "graph", None)
    if graph is None or not graph.has_node(presence.element_id):
        raise RuntimeError("Canvas graph node was not restored")
    graph.nodes[presence.element_id].clear()
    graph.nodes[presence.element_id].update(deepcopy(presence.node_attributes))
    graph.nodes[presence.element_id]["data"] = element
    edge_map = getattr(graph_manager, "edge_objects", None)
    controller_edge_map = getattr(controller, "edges_map", None)
    for edge_id, edge in presence.edge_objects:
        restored_edge = deepcopy(edge)
        if isinstance(edge_map, dict):
            edge_map[edge_id] = restored_edge
        if (
            isinstance(controller_edge_map, dict)
            and controller_edge_map is not edge_map
        ):
            controller_edge_map[edge_id] = restored_edge
    for source, target, attributes in presence.graph_edges:
        if not graph.has_node(source) or not graph.has_node(target):
            raise RuntimeError(
                f"Canvas graph endpoint disappeared during element redo: {source}->{target}"
            )
        graph.add_edge(source, target, **deepcopy(attributes))
    for child_id in list(getattr(element, "children_ids", []) or []):
        child = getattr(controller, "elements_cache", {}).get(str(child_id))
        if child is None:
            raise RuntimeError(
                f"Canvas child disappeared during element redo: {child_id}"
            )
        child.parent_id = presence.element_id


def _capture_selection_state(controller) -> _CanvasSelectionState:
    subject = getattr(controller, "selection_subject", None)
    if subject is None:
        from screen_selector.selector.domain.selection_subject import SelectionSubject

        subject = SelectionSubject.none()
    return _CanvasSelectionState(
        selection_subject=deepcopy(subject),
    )


def _restore_selection_state(controller, state: _CanvasSelectionState) -> None:
    restored = deepcopy(state.selection_subject)
    restore = getattr(controller, "_restore_selection_subject_state", None)
    if callable(restore):
        restore(restored)
    else:
        controller.selection_subject = restored


def _publish_element_presence_change(
    controller,
    *,
    features_changed: bool = False,
) -> None:
    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        update_view = getattr(controller, "update_view", None)
        if not callable(update_view):
            raise RuntimeError("Canvas update participant is unavailable")
        update_view()
        signal = getattr(controller, "elements_changed_signal", None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit()
        if features_changed:
            feature_signal = getattr(controller, "features_changed_signal", None)
            feature_emit = getattr(feature_signal, "emit", None)
            if callable(feature_emit):
                feature_emit()
    finally:
        controller._history_replaying = previous_replaying


def _estimate_element_presence_bytes(presence: _CanvasElementPresence) -> int:
    return 256 + len(repr(presence).encode("utf-8", "replace"))


def _restore_deleted_element_transition(
    controller,
    presence: _CanvasElementPresence,
    feature_states: Mapping[str, _CanvasFeatureState],
    selection: _CanvasSelectionState,
) -> None:
    current = _capture_element_presence(
        controller,
        presence.element_id,
        allow_missing=True,
    )
    if current is not None and not _values_equal(current, presence):
        _remove_element_presence(controller, presence.element_id)
        current = None
    if current is None:
        _add_element_presence(controller, presence)
    _restore_feature_states(controller, feature_states)
    _restore_selection_state(controller, selection)
    _publish_element_presence_change(controller, features_changed=True)
