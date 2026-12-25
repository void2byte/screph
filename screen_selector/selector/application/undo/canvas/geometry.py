"""Canvas history: geometry."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from screen_selector.selector.application.geometry_edit_session import (
    ElementGeometrySnapshot,
)
from ..project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from .support import _preparation_canvas, _values_equal


class CanvasElementGeometryCommand(ProjectCommand):
    """Typed delta for move/resize/vertex edits; never snapshots the project graph."""

    def __init__(
        self,
        controller,
        *,
        before: Mapping[str, ElementGeometrySnapshot],
        after: Mapping[str, ElementGeometrySnapshot],
        label: str,
        generation: int,
        already_applied: bool = False,
    ) -> None:
        before_map = _validated_geometry_map(before)
        after_map = _validated_geometry_map(after)
        if set(before_map) != set(after_map):
            raise ValueError("geometry delta must have identical before/after subjects")
        if not before_map:
            raise ValueError("geometry delta must contain at least one element")
        subjects = tuple(SubjectRef("element", item) for item in sorted(before_map))
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=subjects,
                estimated_bytes=sum(
                    _estimate_geometry_bytes(before_map[item])
                    + _estimate_geometry_bytes(after_map[item])
                    for item in before_map
                ),
            )
        )
        self._controller = controller
        self._before = before_map
        self._after = after_map
        self._skip_first_redo = bool(already_applied)
        self._rollback_snapshots: dict[str, ElementGeometrySnapshot] = {}

    def _prepare_transition(self, direction: TransitionDirection):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        target = self._after if direction is TransitionDirection.REDO else self._before
        projected = _preparation_canvas(self)
        current = _capture_geometry(projected, expected)
        if not _values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas geometry changed outside project history"
            )
        projected.stage_geometry(target)
        self._rollback_snapshots = current
        return current

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            self._rollback_snapshots = {}
            return
        target = self._after if direction is TransitionDirection.REDO else self._before
        _restore_geometry(self._controller, target)
        self._rollback_snapshots = {}

    def _rollback_failed_transition(self, direction, error) -> None:
        del direction, error
        if self._rollback_snapshots:
            _restore_geometry(self._controller, self._rollback_snapshots)
        self._rollback_snapshots = {}


def _validated_geometry_map(
    value: Mapping[str, ElementGeometrySnapshot],
) -> dict[str, ElementGeometrySnapshot]:
    result: dict[str, ElementGeometrySnapshot] = {}
    for raw_id, snapshot in dict(value or {}).items():
        element_id = str(raw_id or "").strip()
        if not element_id or not isinstance(snapshot, ElementGeometrySnapshot):
            raise TypeError(
                "geometry delta requires named ElementGeometrySnapshot values"
            )
        result[element_id] = deepcopy(snapshot)
    return result


def _capture_geometry(controller, expected) -> dict[str, ElementGeometrySnapshot]:
    elements = getattr(controller, "elements_cache", None)
    if not isinstance(elements, Mapping):
        raise TransitionPreparationError("canvas elements participant is unavailable")
    captured: dict[str, ElementGeometrySnapshot] = {}
    for element_id in expected:
        element = elements.get(element_id)
        if element is None:
            raise TransitionPreparationError(
                f"Canvas geometry subject is missing: {element_id}"
            )
        captured[element_id] = ElementGeometrySnapshot.capture(element)
    return captured


def _restore_geometry(controller, snapshots) -> None:
    elements = getattr(controller, "elements_cache", None)
    update_view = getattr(controller, "update_view", None)
    if not isinstance(elements, Mapping) or not callable(update_view):
        raise RuntimeError("canvas geometry participants are unavailable")
    previous_replaying = bool(getattr(controller, "_history_replaying", False))
    controller._history_replaying = True
    try:
        for element_id, snapshot in snapshots.items():
            element = elements.get(element_id)
            if element is None:
                raise RuntimeError(f"Canvas geometry subject disappeared: {element_id}")
            snapshot.restore(element)
        refresh_membership = getattr(
            controller,
            "_mark_selection_area_membership_stale_for_geometry_commit",
            None,
        )
        if callable(refresh_membership):
            for element_id in snapshots:
                refresh_membership(element_id, reason="geometry_history_replay")
        update_view()
        signal = getattr(controller, "elements_changed_signal", None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit()
    finally:
        controller._history_replaying = previous_replaying


def _estimate_geometry_bytes(snapshot: ElementGeometrySnapshot) -> int:
    data = snapshot.geometry_data
    if isinstance(data, (tuple, list)):
        data_bytes = 32 * len(data)
    elif data is None:
        data_bytes = 0
    else:
        data_bytes = 128
    return 96 + len(snapshot.geometry_type.encode("utf-8", "replace")) + data_bytes
