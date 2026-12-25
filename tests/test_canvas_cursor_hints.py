"""The pointer HUD describes the same action and modifier priority as Canvas."""

import pytest
from PySide6.QtCore import QPointF, Qt

from screen_selector.selector.application.creation_tools import CreationIntent, creation_spec
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.gesture_hints import cursor_hint
from test_canvas_interaction_gestures import key, use_tool
from test_canvas_select_drag import scene
from test_selector_canvas_selection_area_multi_selection import (
    _add_element, _mouse_move, _mouse_press, _mouse_drag_move, _mouse_release,
)


@pytest.mark.parametrize("mode,click_create,alternative,action", [
    ("universal", False, "C", "move"),
    ("select", False, "C", "move"),
    ("universal", True, "Alt", "create"),
])
def test_badges_match_the_available_alternative(scene, mode, click_create, alternative, action):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, mode, click_create=click_create)
    canvas.handle_mouse_move(_mouse_move(25, 25))
    hint = cursor_hint(canvas)
    assert hint.action == action
    assert alternative in [item.key for item in hint.alternatives]
    assert canvas.selection_subject == SelectionSubject.none()
    assert history.stack.count() == 0


@pytest.mark.parametrize("mode,action", [("move", "move"), ("resize", "resize")])
def test_dedicated_tool_badge_names_its_one_action(scene, mode, action):
    canvas, view, frame, feature, history = scene
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    use_tool(canvas, mode)
    canvas.handle_mouse_move(_mouse_move(10, 25))
    hint = cursor_hint(canvas)
    assert hint.action == action
    assert history.stack.count() == 0


def test_create_badge_and_cursor_preempt_resize_and_restore_on_release(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "ellipse"))
    canvas.handle_mouse_move(_mouse_move(10, 25))
    assert cursor_hint(canvas).action == "resize"
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor
    hint = cursor_hint(canvas)
    assert hint.shape == "ellipse"
    assert any(item.key == "C" and item.icon == "create" for item in hint.alternatives)
    key(canvas, Qt.Key.Key_C)
    assert cursor_hint(canvas).key == "C"
    assert cursor_hint(canvas).action == "create"
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    key(canvas, Qt.Key.Key_C, release=True)
    assert cursor_hint(canvas).action == "resize"
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor


def test_ctrl_hint_describes_the_selection_set_and_offers_no_creation(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "select")
    canvas.handle_mouse_move(_mouse_move(25, 25))
    key(canvas, Qt.Key.Key_Control, modifiers=Qt.KeyboardModifier.ControlModifier)
    hint = cursor_hint(canvas)
    assert hint.action == "select" and hint.key == "Ctrl"
    assert not any(item.icon == "create" for item in hint.alternatives)
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_shift_before_press_means_marquee_but_during_resize_means_proportions(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    canvas.handle_mouse_move(_mouse_move(10, 25))
    key(canvas, Qt.Key.Key_Shift)
    assert cursor_hint(canvas).action == "marquee"
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    key(canvas, Qt.Key.Key_Shift, release=True)
    canvas.handle_mouse_press(_mouse_press(10, 25, Qt.KeyboardModifier.NoModifier))
    key(canvas, Qt.Key.Key_Shift)
    hint = cursor_hint(canvas)
    assert hint.action == "resize"
    assert any(item.key == "Shift" and item.icon == "proportions" for item in hint.alternatives)
    key(canvas, Qt.Key.Key_Escape)


def test_overlap_badge_disappears_when_a_gesture_is_latched(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    _add_element(canvas, "larger", (0, 0, 50, 50))
    canvas.handle_mouse_move(_mouse_move(25, 25))
    assert any(item.icon == "cycle" for item in cursor_hint(canvas).alternatives)
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert not any(item.icon in {"cycle", "create"} for item in cursor_hint(canvas).alternatives)
    canvas.handle_mouse_move(_mouse_drag_move(35, 40))
    assert cursor_hint(canvas).action == "move"
    assert any(item.icon == "axis" for item in cursor_hint(canvas).alternatives)
    canvas.handle_mouse_release(_mouse_release(35, 40))


def test_cursor_hint_reuses_one_current_pick_for_action_and_overlap_count(scene, monkeypatch):
    from screen_selector.selector.ui.canvas.interaction import gesture_hints
    from screen_selector.selector.ui.canvas.interaction.frames import picking

    canvas, _view, _frame, _feature, _history = scene
    use_tool(canvas)
    _add_element(canvas, "larger", (0, 0, 50, 50))
    canvas.handle_mouse_move(_mouse_move(25, 25))
    original = picking.subjects_at_point
    calls = []

    def counted_pick(controller, point, **kwargs):
        calls.append(QPointF(point))
        return original(controller, point, **kwargs)

    monkeypatch.setattr(picking, "subjects_at_point", counted_pick)
    monkeypatch.setattr(gesture_hints, "subjects_at_point", counted_pick)
    hint = cursor_hint(canvas)

    assert len(calls) == 1
    assert hint.action == "move"
    assert any(item.icon == "cycle" for item in hint.alternatives)


def test_click_creation_cursor_changes_to_edit_only_after_drag_threshold(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=True)
    canvas.handle_mouse_move(_mouse_move(25, 25))
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    assert cursor_hint(canvas).action == "create"
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    canvas.handle_mouse_move(_mouse_drag_move(45, 45))
    assert view.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    assert cursor_hint(canvas).action == "move"


def test_hud_is_below_cursor_transparent_and_hidden_for_pan_and_leave(scene, qtbot):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    view.resize(900, 600)
    view.show()
    canvas.handle_mouse_move(_mouse_move(25, 25))
    hud = view.cursor_action_hint
    assert not hud.isHidden()
    pointer = view.map_canvas_to_widget(canvas.current_mouse_pos)
    assert hud.y() >= pointer.y() + hud.GAP
    assert hud.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert view.grab().isNull() is False
    from PySide6.QtTest import QTest
    QTest.keyPress(view, Qt.Key.Key_Space)
    assert hud.isHidden()
    QTest.keyRelease(view, Qt.Key.Key_Space)
    assert not hud.isHidden()
    view.mouse_leave_signal.emit()
    assert hud.isHidden()
    canvas.update_view()
    assert hud.isHidden()


def test_hud_preference_hides_immediately_and_preserves_gesture_behavior(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    view.resize(900, 600)
    view.show()
    canvas.handle_mouse_move(_mouse_move(25, 25))
    hud = view.cursor_action_hint
    assert not hud.isHidden()

    view.set_cursor_hints_enabled(False)
    assert hud.isHidden()
    key(canvas, Qt.Key.Key_C)
    canvas.handle_mouse_move(_mouse_move(26, 26))
    canvas.update_view()
    assert hud.isHidden()
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor

    view.set_cursor_hints_enabled(True)
    assert not hud.isHidden()
    assert hud.hint.key == "C"
    assert hud.hint.action == "create"
    view.set_cursor_hints_enabled(False)
    canvas.handle_mouse_press(_mouse_press(26, 26, Qt.KeyboardModifier.NoModifier))
    assert canvas.element_controller.region_draft is not None
    assert hud.isHidden()
    key(canvas, Qt.Key.Key_Escape)


def test_hud_never_flips_above_pointer_at_bottom_edge(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    view.resize(900, 600)
    view.show()
    key(canvas, Qt.Key.Key_C)  # A held create key has a hint at any point.
    canvas.handle_mouse_move(_mouse_move(25, view.height() - 8))
    assert cursor_hint(canvas).action == "create"
    assert view.cursor_action_hint.isHidden()
    key(canvas, Qt.Key.Key_C, release=True)


def test_ctrl_does_not_change_explicit_creation_cursor(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "create")
    canvas.handle_mouse_move(_mouse_move(25, 25))
    key(canvas, Qt.Key.Key_Control)
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor


@pytest.mark.parametrize("click_create", [False, True])
def test_ctrl_shift_advertises_selection_toggle_instead_of_marquee(scene, click_create):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=click_create)
    canvas.handle_mouse_move(_mouse_move(25, 25))
    modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    key(canvas, Qt.Key.Key_Shift, modifiers=modifiers)
    assert cursor_hint(canvas).action == "select"
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor
    canvas.handle_mouse_press(_mouse_press(25, 25, modifiers))
    assert SelectionSubject.element(frame.id) in canvas.selection_set
    assert not canvas.object_marquee_active


@pytest.mark.parametrize("guard", ["locked", "hidden"])
def test_unavailable_creation_layer_is_not_advertised(scene, monkeypatch, guard):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    if guard == "locked":
        monkeypatch.setattr(view, "layer_locked", lambda layer: layer == "annotations")
    else:
        monkeypatch.setattr(view, "layer_visible", lambda layer: layer != "annotations")
    canvas.handle_mouse_move(_mouse_move(70, 70))  # visible feature, different owner layer
    hint = cursor_hint(canvas)
    assert not any(item.icon == "create" for item in hint.alternatives)
    key(canvas, Qt.Key.Key_C)
    assert cursor_hint(canvas).action == "blocked"
    assert view.cursor().shape() == Qt.CursorShape.ForbiddenCursor
    canvas.handle_mouse_press(_mouse_press(70, 70, Qt.KeyboardModifier.NoModifier))
    assert canvas.element_controller.region_draft is None
    assert canvas.selection_subject == SelectionSubject.none()


def test_rect_creation_does_not_advertise_unimplemented_shift_constraint(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    key(canvas, Qt.Key.Key_C)
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert canvas.element_controller.region_draft is not None
    assert not any(item.key == "Shift" for item in cursor_hint(canvas).alternatives)


def test_overlap_cycle_refreshes_pinned_handle_before_next_press(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    larger = _add_element(canvas, "larger", (25, 0, 75, 50))
    canvas.handle_mouse_move(_mouse_move(25, 25))
    assert cursor_hint(canvas).action == "move"
    key(canvas, Qt.Key.Key_BracketRight)
    assert canvas.hover_element_id == larger.id
    assert cursor_hint(canvas).action == "resize"
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert canvas._universal_resize_target.subject.id == larger.id
