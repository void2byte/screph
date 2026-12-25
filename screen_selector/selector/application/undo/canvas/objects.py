"""Canvas history: objects."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping, Set
from dataclasses import dataclass
from ..project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from .support import _preparation_canvas, _values_equal

_CANVAS_OBJECT_FLAG_ATTRIBUTES = {
    "hidden_element_ids": "element",
    "hidden_feature_ids": "feature",
    "hidden_edge_ids": "edge",
    "locked_canvas_objects": "canvas_object",
}


_CANVAS_MAPPING_ITEM_ATTRIBUTES = {
    "edges_map": "edge",
    "feature_matches_cache": "feature_match",
    "markup_groups_cache": "markup_group",
}


@dataclass(frozen=True, slots=True)
class _CanvasObjectFlagState:
    attribute: str
    members: tuple[object, ...]
    present: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class _CanvasMappingItemState:
    attribute: str
    item_id: str
    value: object | None
    operation_history: tuple[object, ...] | None


class CanvasObjectFlagCommand(ProjectCommand):
    """Bounded visibility/lock delta for only the requested Canvas objects."""

    def __init__(
        self,
        controller,
        *,
        before: _CanvasObjectFlagState,
        after: _CanvasObjectFlagState,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        if before.attribute != after.attribute or before.members != after.members:
            raise ValueError("Canvas object flag delta participants do not match")
        if before.present == after.present:
            raise ValueError("Canvas object flag delta must change state")
        subjects = tuple(
            _flag_subject_ref(before.attribute, member) for member in before.members
        )
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=subjects,
                estimated_bytes=128
                + len(repr((before, after)).encode("utf-8", "replace")),
            )
        )
        self._controller = controller
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._skip_first_redo = bool(already_applied)
        self._rollback_state: _CanvasObjectFlagState | None = None

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_object_flag_state(
            projected,
            expected.attribute,
            expected.members,
        )
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas object flags changed outside project history: "
                + expected.attribute
            )
        self._rollback_state = current
        projected.stage_flags(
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
        _restore_object_flag_state(self._controller, target)
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_state is not None:
            _restore_object_flag_state(self._controller, self._rollback_state)
        self._rollback_state = None


class CanvasMappingItemCommand(ProjectCommand):
    """Bounded create/update/delete command for one canonical mapping item."""

    def __init__(
        self,
        controller,
        *,
        before: _CanvasMappingItemState,
        after: _CanvasMappingItemState,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        if before.attribute != after.attribute or before.item_id != after.item_id:
            raise ValueError("Canvas mapping delta participants do not match")
        if _values_equal(before, after):
            raise ValueError("Canvas mapping delta must change state")
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=(
                    SubjectRef(
                        _CANVAS_MAPPING_ITEM_ATTRIBUTES[before.attribute],
                        before.item_id,
                    ),
                ),
                estimated_bytes=(
                    192 + len(repr((before, after)).encode("utf-8", "replace"))
                ),
            )
        )
        self._controller = controller
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._skip_first_redo = bool(already_applied)
        self._rollback_state: _CanvasMappingItemState | None = None

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_mapping_item_state(
            projected,
            expected.attribute,
            expected.item_id,
        )
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas mapping item changed outside project history: "
                + expected.item_id
            )
        self._rollback_state = current
        projected.stage_mapping(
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
        _restore_mapping_item_state(self._controller, target)
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_state is not None:
            _restore_mapping_item_state(self._controller, self._rollback_state)
        self._rollback_state = None


class CanvasLayerStateCommand(ProjectCommand):
    """Small project command for Canvas layer visibility/order settings."""

    def __init__(
        self,
        controller,
        *,
        before: Mapping,
        after: Mapping,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        before_state = deepcopy(dict(before or {}))
        after_state = deepcopy(dict(after or {}))
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=(SubjectRef("canvas_layer_stack", "canonical"),),
                estimated_bytes=(
                    len(repr(before_state).encode("utf-8", "replace"))
                    + len(repr(after_state).encode("utf-8", "replace"))
                ),
            )
        )
        self._controller = controller
        self._before = before_state
        self._after = after_state
        self._skip_first_redo = bool(already_applied)
        self._rollback_state: dict | None = None

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_layer_state(projected)
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas layer state changed outside project history"
            )
        self._rollback_state = current
        projected.stage_layer(
            self._after if direction is TransitionDirection.REDO else self._before
        )
        return current

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._rollback_state = None
            return
        _restore_layer_state(
            self._controller,
            self._after if direction is TransitionDirection.REDO else self._before,
        )
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_state is not None:
            _restore_layer_state(self._controller, self._rollback_state)
        self._rollback_state = None


def _capture_object_flag_state(
    controller,
    attribute: str,
    members,
) -> _CanvasObjectFlagState:
    normalized_attribute = str(attribute or "").strip()
    if normalized_attribute not in _CANVAS_OBJECT_FLAG_ATTRIBUTES:
        raise ValueError(
            f"unsupported Canvas object-state participant: {normalized_attribute!r}"
        )
    target = getattr(controller, normalized_attribute, None)
    if not isinstance(target, Set):
        raise TransitionPreparationError(
            f"Canvas object-state participant is unavailable: {normalized_attribute}"
        )
    normalized_members = tuple(
        sorted(
            {deepcopy(member) for member in tuple(members or ())},
            key=repr,
        )
    )
    if not normalized_members:
        raise ValueError("Canvas object-state delta requires at least one member")
    present = tuple(member for member in normalized_members if member in target)
    return _CanvasObjectFlagState(
        attribute=normalized_attribute,
        members=normalized_members,
        present=present,
    )


def _capture_mapping_item_state(
    controller,
    attribute: str,
    item_id: str,
) -> _CanvasMappingItemState:
    normalized_attribute = str(attribute or "").strip()
    normalized_id = str(item_id or "").strip()
    if normalized_attribute not in _CANVAS_MAPPING_ITEM_ATTRIBUTES:
        raise ValueError(
            f"unsupported Canvas mapping participant: {normalized_attribute!r}"
        )
    if not normalized_id:
        raise ValueError("Canvas mapping delta requires an item id")
    target = getattr(controller, normalized_attribute, None)
    if not isinstance(target, Mapping):
        raise TransitionPreparationError(
            f"Canvas mapping participant is unavailable: {normalized_attribute}"
        )
    history = None
    if normalized_attribute == "feature_matches_cache":
        history = tuple(
            deepcopy(list(getattr(controller, "feature_operation_history", []) or []))
        )
    value = target.get(normalized_id)
    if normalized_attribute == "edges_map":
        graph_edges = getattr(
            getattr(controller, "graph_manager", None),
            "edge_objects",
            None,
        )
        if isinstance(graph_edges, Mapping) and graph_edges is not target:
            graph_value = graph_edges.get(normalized_id)
            if not _values_equal(value, graph_value):
                raise TransitionPreparationError(
                    f"Canvas edge stores diverged for edge: {normalized_id}"
                )
    return _CanvasMappingItemState(
        attribute=normalized_attribute,
        item_id=normalized_id,
        value=deepcopy(value) if value is not None else None,
        operation_history=history,
    )


def _restore_object_flag_state(
    controller,
    state: _CanvasObjectFlagState,
) -> None:
    target = getattr(controller, state.attribute, None)
    if not isinstance(target, set):
        raise RuntimeError(
            f"Canvas object-state participant disappeared: {state.attribute}"
        )
    target.difference_update(state.members)
    target.update(deepcopy(state.present))
    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        update_view = getattr(controller, "update_view", None)
        if not callable(update_view):
            raise RuntimeError("Canvas update participant is unavailable")
        update_view()
        subjects_by_kind: dict[str, list[str]] = {}
        for member in state.members:
            subject = _flag_subject_ref(state.attribute, member)
            subjects_by_kind.setdefault(subject.kind, []).append(subject.subject_id)
        for kind, object_ids in subjects_by_kind.items():
            # Restored members may have different visibility/lock values. Use
            # the existing subject-change payload; projections read owner state
            # rather than treating the whole delta as one visible/locked flag.
            controller.canvas_object_state_changed.emit(
                {"kind": kind, "object_ids": object_ids}
            )
    finally:
        controller._history_replaying = previous_replaying


def _restore_mapping_item_state(
    controller,
    state: _CanvasMappingItemState,
) -> None:
    target = getattr(controller, state.attribute, None)
    if not isinstance(target, dict):
        raise RuntimeError(f"Canvas mapping participant disappeared: {state.attribute}")
    if state.value is None:
        target.pop(state.item_id, None)
    else:
        target[state.item_id] = deepcopy(state.value)
    if state.attribute == "edges_map":
        graph_edges = getattr(
            getattr(controller, "graph_manager", None),
            "edge_objects",
            None,
        )
        if isinstance(graph_edges, dict) and graph_edges is not target:
            if state.value is None:
                graph_edges.pop(state.item_id, None)
            else:
                graph_edges[state.item_id] = deepcopy(state.value)
    if state.operation_history is not None and hasattr(
        controller,
        "feature_operation_history",
    ):
        controller.feature_operation_history = deepcopy(list(state.operation_history))
    if (
        state.attribute == "feature_matches_cache"
        and getattr(controller, "selected_feature_match_id", None) not in target
    ):
        controller.selected_feature_match_id = None

    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        update_view = getattr(controller, "update_view", None)
        if not callable(update_view):
            raise RuntimeError("Canvas update participant is unavailable")
        update_view()
        signal_name = (
            "features_changed_signal"
            if state.attribute == "feature_matches_cache"
            else (
                "markup_groups_changed_signal"
                if state.attribute == "markup_groups_cache"
                else "edges_changed_signal"
            )
        )
        signal = getattr(controller, signal_name, None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit()
    finally:
        controller._history_replaying = previous_replaying


def _capture_layer_state(controller) -> dict:
    getter = getattr(controller, "project_canvas_layer_state", None)
    if not callable(getter):
        raise TransitionPreparationError("Canvas layer participant is unavailable")
    return deepcopy(dict(getter() or {}))


def _restore_layer_state(controller, state: Mapping) -> None:
    restore = getattr(controller, "restore_project_canvas_layer_state", None)
    if not callable(restore):
        raise RuntimeError("Canvas layer restore participant is unavailable")
    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        restore(deepcopy(dict(state or {})))
    finally:
        controller._history_replaying = previous_replaying


def _flag_subject_ref(attribute: str, member) -> SubjectRef:
    if attribute == "locked_canvas_objects" and isinstance(member, tuple):
        raw_kind, raw_id = member
        kind = str(getattr(raw_kind, "value", raw_kind) or "canvas_object")
        return SubjectRef(kind, str(raw_id))
    return SubjectRef(
        _CANVAS_OBJECT_FLAG_ATTRIBUTES[attribute],
        str(member),
    )
