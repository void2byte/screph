"""Canvas history: features."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from dataclasses import dataclass
from ..project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from .support import _preparation_canvas, _values_equal, _source_remap_snapshots


@dataclass(frozen=True, slots=True)
class _CanvasFeatureState:
    feature_id: str
    feature: object


@dataclass(frozen=True, slots=True)
class _CanvasFeatureAggregateState:
    """Bounded project state owned by one feature lifecycle operation."""

    feature_id: str
    feature: object | None
    matches: tuple[tuple[str, object], ...]
    hidden: bool
    locked_keys: tuple[object, ...]
    operation_history: tuple[object, ...]


class CanvasFeatureStateCommand(ProjectCommand):
    """Bounded replacement of one feature after a geometry edit."""

    def __init__(
        self,
        controller,
        *,
        before: _CanvasFeatureState,
        after: _CanvasFeatureState,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        if before.feature_id != after.feature_id:
            raise ValueError("feature delta must target one feature")
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=(SubjectRef("feature", before.feature_id),),
                estimated_bytes=(
                    256
                    + len(repr(before.feature).encode("utf-8", "replace"))
                    + len(repr(after.feature).encode("utf-8", "replace"))
                ),
            )
        )
        self._controller = controller
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._skip_first_redo = bool(already_applied)
        self._rollback_state: _CanvasFeatureState | None = None

    def _prepare_source_remap(self, remap_subject):
        return _source_remap_snapshots(self, remap_subject, {
            "_before": lambda state: (state.feature,),
            "_after": lambda state: (state.feature,),
        })

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_feature_state(projected, expected.feature_id)
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas feature changed outside project history: " + expected.feature_id
            )
        self._rollback_state = current
        target = self._after if direction is TransitionDirection.REDO else self._before
        projected.stage_features({target.feature_id: target})
        return current

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._rollback_state = None
            return
        target = self._after if direction is TransitionDirection.REDO else self._before
        _restore_feature_state(self._controller, target)
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_state is not None:
            _restore_feature_state(self._controller, self._rollback_state)
        self._rollback_state = None


class CanvasFeaturePresenceCommand(ProjectCommand):
    """Bounded create/delete command for one feature and its owned matches."""

    def __init__(
        self,
        controller,
        *,
        before: _CanvasFeatureAggregateState,
        after: _CanvasFeatureAggregateState,
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        if before.feature_id != after.feature_id:
            raise ValueError("feature presence delta must target one feature")
        if (before.feature is None) == (after.feature is None):
            raise ValueError(
                "feature presence delta must create or delete exactly one feature"
            )
        affected = [SubjectRef("feature", before.feature_id)]
        match_ids = sorted(
            {item[0] for item in before.matches}.union(
                item[0] for item in after.matches
            )
        )
        affected.extend(SubjectRef("feature_match", item) for item in match_ids)
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=tuple(affected),
                estimated_bytes=(
                    _estimate_feature_aggregate_bytes(before)
                    + _estimate_feature_aggregate_bytes(after)
                ),
            )
        )
        self._controller = controller
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._skip_first_redo = bool(already_applied)
        self._rollback_state: _CanvasFeatureAggregateState | None = None

    def _prepare_source_remap(self, remap_subject):
        return _source_remap_snapshots(self, remap_subject, {
            "_before": lambda state: (state.feature,),
            "_after": lambda state: (state.feature,),
        })

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        projected = _preparation_canvas(self)
        current = _capture_feature_aggregate_state(
            projected,
            expected.feature_id,
        )
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas feature lifecycle state changed outside project history: "
                + expected.feature_id
            )
        self._rollback_state = current
        projected.stage_feature_presence(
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
        _restore_feature_aggregate_state(self._controller, target)
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_state is not None:
            _restore_feature_aggregate_state(
                self._controller,
                self._rollback_state,
            )
        self._rollback_state = None


def _validated_feature_state_map(
    value,
) -> dict[str, _CanvasFeatureState]:
    result: dict[str, _CanvasFeatureState] = {}
    for state in tuple(value or ()):
        if not isinstance(state, _CanvasFeatureState):
            raise TypeError("feature participant requires _CanvasFeatureState values")
        feature_id = str(state.feature_id or "").strip()
        if not feature_id or feature_id in result:
            raise ValueError("feature participant ids must be unique and non-empty")
        result[feature_id] = deepcopy(state)
    return result


def _capture_feature_state(controller, feature_id: str) -> _CanvasFeatureState:
    normalized = str(feature_id or "").strip()
    features = getattr(controller, "features_cache", None)
    if not normalized or not isinstance(features, Mapping):
        raise TransitionPreparationError("Canvas feature participant is unavailable")
    feature = features.get(normalized)
    if feature is None:
        raise TransitionPreparationError(
            f"Canvas feature subject is missing: {normalized}"
        )
    return _CanvasFeatureState(normalized, deepcopy(feature))


def _capture_feature_aggregate_state(
    controller,
    feature_id: str,
) -> _CanvasFeatureAggregateState:
    normalized = str(feature_id or "").strip()
    features = getattr(controller, "features_cache", None)
    if not normalized or not isinstance(features, Mapping):
        raise TransitionPreparationError(
            "Canvas feature lifecycle participant is unavailable"
        )
    feature = features.get(normalized)
    matches_map = getattr(controller, "feature_matches_cache", None)
    if not isinstance(matches_map, Mapping):
        matches_map = getattr(controller, "feature_matches_map", None)
    if not isinstance(matches_map, Mapping):
        matches_map = {}
    matches = tuple(
        sorted(
            (
                (str(match_id), deepcopy(match))
                for match_id, match in matches_map.items()
                if str(getattr(match, "feature_id", "") or "") == normalized
            ),
            key=lambda item: item[0],
        )
    )
    hidden_ids = getattr(controller, "hidden_feature_ids", set())
    locked_objects = getattr(controller, "locked_canvas_objects", set())
    locked_keys = tuple(
        sorted(
            (
                deepcopy(key)
                for key in locked_objects
                if _canvas_object_key_matches(key, "feature", normalized)
            ),
            key=repr,
        )
    )
    operation_history = tuple(
        deepcopy(list(getattr(controller, "feature_operation_history", []) or []))
    )
    return _CanvasFeatureAggregateState(
        feature_id=normalized,
        feature=deepcopy(feature) if feature is not None else None,
        matches=matches,
        hidden=normalized in hidden_ids,
        locked_keys=locked_keys,
        operation_history=operation_history,
    )


def _capture_owned_feature_states(
    controller,
    owner_element_id: str,
) -> dict[str, _CanvasFeatureState]:
    normalized_owner = str(owner_element_id or "").strip()
    features = getattr(controller, "features_cache", None)
    if not normalized_owner or not isinstance(features, Mapping):
        raise TransitionPreparationError(
            "Canvas owned-feature participant is unavailable"
        )
    result: dict[str, _CanvasFeatureState] = {}
    for raw_id, feature in features.items():
        if str(getattr(feature, "owner_element_id", "") or "") != normalized_owner:
            continue
        feature_id = str(raw_id or "").strip()
        if not feature_id:
            raise TransitionPreparationError(
                "Canvas owned feature has an empty identifier"
            )
        result[feature_id] = _CanvasFeatureState(feature_id, deepcopy(feature))
    return result


def _capture_feature_states(
    controller,
    expected: Mapping[str, _CanvasFeatureState],
) -> dict[str, _CanvasFeatureState]:
    return {
        feature_id: _capture_feature_state(controller, feature_id)
        for feature_id in expected
    }


def _restore_feature_state(controller, state: _CanvasFeatureState) -> None:
    _restore_feature_states(controller, {state.feature_id: state})
    _publish_feature_state_change(controller)


def _restore_feature_aggregate_state(
    controller,
    state: _CanvasFeatureAggregateState,
) -> None:
    features = getattr(controller, "features_cache", None)
    if not isinstance(features, dict):
        raise RuntimeError("Canvas feature lifecycle participant is unavailable")
    feature_id = state.feature_id
    matches_map = getattr(controller, "feature_matches_cache", None)
    if not isinstance(matches_map, dict):
        matches_map = getattr(controller, "feature_matches_map", None)
    if matches_map is not None and not isinstance(matches_map, dict):
        raise RuntimeError("Canvas feature match participant is unavailable")

    if state.feature is None:
        features.pop(feature_id, None)
    else:
        features[feature_id] = deepcopy(state.feature)

    if isinstance(matches_map, dict):
        for match_id, match in tuple(matches_map.items()):
            if str(getattr(match, "feature_id", "") or "") == feature_id:
                matches_map.pop(match_id, None)
        for match_id, match in state.matches:
            matches_map[match_id] = deepcopy(match)

    hidden_ids = getattr(controller, "hidden_feature_ids", None)
    if isinstance(hidden_ids, set):
        hidden_ids.discard(feature_id)
        if state.hidden:
            hidden_ids.add(feature_id)

    locked_objects = getattr(controller, "locked_canvas_objects", None)
    if isinstance(locked_objects, set):
        locked_objects.difference_update(
            key
            for key in tuple(locked_objects)
            if _canvas_object_key_matches(key, "feature", feature_id)
        )
        locked_objects.update(deepcopy(state.locked_keys))

    if hasattr(controller, "feature_operation_history"):
        controller.feature_operation_history = deepcopy(list(state.operation_history))
    if getattr(controller, "selected_feature_id", None) not in features:
        controller.selected_feature_id = None
    if (
        isinstance(matches_map, dict)
        and getattr(
            controller,
            "selected_feature_match_id",
            None,
        )
        not in matches_map
    ):
        controller.selected_feature_match_id = None
    _publish_feature_state_change(controller)


def _restore_feature_states(
    controller,
    states: Mapping[str, _CanvasFeatureState],
) -> None:
    features = getattr(controller, "features_cache", None)
    if not isinstance(features, dict):
        raise RuntimeError("Canvas feature participant is unavailable")
    for feature_id, state in states.items():
        current = features.get(feature_id)
        if current is None:
            raise RuntimeError(f"Canvas feature disappeared: {feature_id}")
        restored = deepcopy(state.feature)
        current_values = getattr(current, "__dict__", None)
        restored_values = getattr(restored, "__dict__", None)
        if isinstance(current_values, dict) and isinstance(restored_values, dict):
            current_values.clear()
            current_values.update(restored_values)
        else:
            features[feature_id] = restored


def _publish_feature_state_change(controller) -> None:
    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        signal = getattr(controller, "features_changed_signal", None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit()
        update_view = getattr(controller, "update_view", None)
        if not callable(update_view):
            raise RuntimeError("Canvas update participant is unavailable")
        update_view()
    finally:
        controller._history_replaying = previous_replaying


def _estimate_feature_state_bytes(state: _CanvasFeatureState) -> int:
    return 128 + len(repr(state.feature).encode("utf-8", "replace"))


def _estimate_feature_aggregate_bytes(
    state: _CanvasFeatureAggregateState,
) -> int:
    return 256 + len(repr(state).encode("utf-8", "replace"))


def _canvas_object_key_matches(key, kind: str, object_id: str) -> bool:
    if not isinstance(key, tuple) or len(key) != 2:
        return False
    raw_kind, raw_id = key
    resolved_kind = str(getattr(raw_kind, "value", raw_kind) or "")
    return resolved_kind == kind and str(raw_id or "") == object_id
