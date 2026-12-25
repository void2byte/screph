from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from screen_selector.selector.ui.canvas.interaction.input_state import (CanvasInputAction, CanvasInputCursor, CanvasInputGesture, CanvasInputPoint, CanvasInputStateMachine, CanvasPointerButton)


def _point(x: float, y: float) -> CanvasInputPoint:
    return CanvasInputPoint(x, y)


def test_input_state_machine_has_no_qt_widget_dependency() -> None:
    source = Path(
        "screen_selector/selector/ui/canvas/interaction/input_state.py"
    ).read_text(encoding="utf-8")
    assert "PySide6" not in source
    assert "QWidget" not in source


def test_pan_is_one_explicit_gesture_with_incremental_delta() -> None:
    state = CanvasInputStateMachine()
    armed = state.press_space(auto_repeat=False)
    assert armed.action is CanvasInputAction.SPACE_PAN_ARMED
    assert armed.cursor is CanvasInputCursor.OPEN_HAND

    started = state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(100, 80),
        canvas_point=_point(5, 4),
        read_only=False,
    )
    assert started.action is CanvasInputAction.PAN_STARTED
    assert state.snapshot().gesture is CanvasInputGesture.PANNING

    first = state.move(
        global_point=_point(103, 75),
        canvas_point=_point(7, 3),
        read_only=True,
    )
    second = state.move(
        global_point=_point(110, 76),
        canvas_point=_point(9, 3),
        read_only=True,
    )
    assert first.pan_delta == _point(3, -5)
    assert second.pan_delta == _point(7, 1)

    finished = state.release(
        button=CanvasPointerButton.OTHER,
        canvas_point=_point(9, 3),
        read_only=True,
    )
    assert finished.action is CanvasInputAction.PAN_FINISHED
    assert finished.cursor is CanvasInputCursor.OPEN_HAND
    assert state.snapshot().gesture is CanvasInputGesture.IDLE


def test_left_press_on_the_margin_drags_the_view_even_in_read_only_and_profile_mode() -> None:
    state = CanvasInputStateMachine()
    state.set_profile_line_mode(True)

    started = state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(40, 30),
        canvas_point=_point(-12, -8),
        read_only=True,
        on_margin=True,
    )
    assert started.action is CanvasInputAction.PAN_STARTED
    assert started.cursor is CanvasInputCursor.CLOSED_HAND
    moved = state.move(global_point=_point(55, 20), canvas_point=_point(-12, -8), read_only=True)
    assert moved.pan_delta == _point(15, -10)
    finished = state.release(button=CanvasPointerButton.LEFT, canvas_point=_point(-12, -8), read_only=True)
    assert finished.action is CanvasInputAction.PAN_FINISHED
    # The profile mode of the image itself is untouched by the drag.
    assert finished.cursor is CanvasInputCursor.CROSSHAIR

    # The same press over the image is not a drag of the view.
    over_image = state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(40, 30),
        canvas_point=_point(12, 8),
        read_only=True,
    )
    assert over_image.action is CanvasInputAction.READ_ONLY_BLOCKED


def test_press_precedence_matches_canvas_overlay_and_profile_contract() -> None:
    state = CanvasInputStateMachine()
    state.set_profile_line_mode(True)

    component = state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(0, 0),
        canvas_point=_point(1, 2),
        read_only=True,
        component_overlay_hit=True,
        temporal_overlay_hit=True,
    )
    assert component.action is CanvasInputAction.COMPONENT_OVERLAY_CLICKED

    blocked = state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(0, 0),
        canvas_point=_point(1, 2),
        read_only=True,
        temporal_overlay_hit=True,
    )
    assert blocked.action is CanvasInputAction.READ_ONLY_BLOCKED

    profile = state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(0, 0),
        canvas_point=_point(1, 2),
        read_only=False,
        temporal_overlay_hit=True,
    )
    assert profile.action is CanvasInputAction.PROFILE_STARTED
    assert profile.profile_line == (_point(1, 2), _point(1, 2))


def test_profile_lifecycle_cannot_overlap_pan_and_retains_final_line() -> None:
    state = CanvasInputStateMachine()
    assert state.set_profile_line_mode(True) is CanvasInputCursor.CROSSHAIR
    state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(10, 10),
        canvas_point=_point(2, 3),
        read_only=False,
    )
    changed = state.move(
        global_point=_point(12, 10),
        canvas_point=_point(8, 3),
        read_only=False,
    )
    assert changed.action is CanvasInputAction.PROFILE_CHANGED
    assert changed.profile_line == (_point(2, 3), _point(8, 3))

    finished = state.release(
        button=CanvasPointerButton.LEFT,
        canvas_point=_point(9, 4),
        read_only=False,
    )
    snapshot = state.snapshot()
    assert finished.action is CanvasInputAction.PROFILE_FINISHED
    assert finished.cursor is CanvasInputCursor.CROSSHAIR
    assert snapshot.gesture is CanvasInputGesture.IDLE
    assert snapshot.profile_line == (_point(2, 3), _point(9, 4))
    assert not snapshot.is_panning
    assert not snapshot.is_profile_dragging


def test_focus_loss_resets_capture_but_preserves_profile_mode_and_line() -> None:
    state = CanvasInputStateMachine()
    state.set_profile_line_mode(True)
    state.press(
        button=CanvasPointerButton.LEFT,
        global_point=_point(0, 0),
        canvas_point=_point(1, 1),
        read_only=False,
    )
    reset = state.focus_lost()
    snapshot = state.snapshot()
    assert reset.action is CanvasInputAction.FOCUS_RESET
    assert reset.cursor is CanvasInputCursor.CROSSHAIR
    assert snapshot.gesture is CanvasInputGesture.IDLE
    assert snapshot.profile_line_enabled is True
    assert snapshot.profile_line == (_point(1, 1), _point(1, 1))


def test_space_release_restores_profile_cursor_instead_of_losing_mode() -> None:
    state = CanvasInputStateMachine()
    state.set_profile_line_mode(True)
    assert state.press_space(auto_repeat=False).cursor is CanvasInputCursor.OPEN_HAND
    released = state.release_space(auto_repeat=False)
    assert released.action is CanvasInputAction.SPACE_PAN_DISARMED
    assert released.cursor is CanvasInputCursor.CROSSHAIR


def test_snapshot_is_immutable_and_coordinates_reject_non_finite_values() -> None:
    snapshot = CanvasInputStateMachine().snapshot()
    with pytest.raises(FrozenInstanceError):
        snapshot.space_pan_active = True
    with pytest.raises(ValueError, match="finite"):
        CanvasInputPoint(float("nan"), 0)
