"""Canvas tools and gestures share one document, selection, history and draft owner."""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest

from screen_selector.selector.application.creation_tools import CreationIntent, creation_spec
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.shared.enums import InteractionMode
from test_canvas_select_drag import scene
from test_selector_canvas_selection_area_multi_selection import (
    _add_element, _mouse_press, _mouse_move, _mouse_drag_move, _mouse_release,
)


def key(canvas, code, *, release=False, modifiers=Qt.KeyboardModifier.NoModifier):
    event = QKeyEvent(QEvent.Type.KeyRelease if release else QEvent.Type.KeyPress, code, modifiers)
    canvas.handle_frame_key_event(event)
    return event


def click(canvas, x, y, modifiers=Qt.KeyboardModifier.NoModifier):
    canvas.handle_mouse_press(_mouse_press(x, y, modifiers))
    canvas.handle_mouse_release(_mouse_release(x, y))


def drag(canvas, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
    canvas.handle_mouse_press(_mouse_press(*start, modifiers))
    canvas.handle_mouse_move(_mouse_drag_move(*end))
    canvas.handle_mouse_release(_mouse_release(*end))


def use_tool(canvas, mode="universal", *, click_create=False):
    assert canvas.set_click_create(click_create)
    canvas.set_mode(mode)
    assert canvas.mode == InteractionMode(mode)


def test_every_edit_tool_is_available_and_the_universal_one_needs_no_profile(scene):
    canvas, view, frame, feature, history = scene
    for mode in ("universal", "select", "move", "resize", "relation", "navigate"):
        canvas.set_mode(mode)
        assert canvas.mode == InteractionMode(mode)
        assert canvas.interaction_policy.effective_mode == InteractionMode(mode)
    assert not canvas.click_create
    assert history.stack.count() == 0


def test_move_tool_drags_the_selected_frame_where_universal_takes_the_nearest(scene):
    canvas, view, frame, feature, history = scene
    larger = _add_element(canvas, "large", (0, 0, 55, 55))
    canvas.set_selection_subject(SelectionSubject.element(larger.id))

    use_tool(canvas, "move")
    drag(canvas, (25, 25), (40, 40))
    assert (larger.x1, larger.y1) == (15, 15)
    assert (frame.x1, frame.y1) == (10, 10)
    assert canvas.selection_subject == SelectionSubject.element(larger.id)
    assert history.undo().ok
    assert (larger.x1, larger.y1) == (0, 0)

    # The same gesture with the universal tool acts on the frame it hits first.
    use_tool(canvas, "universal")
    canvas.set_selection_subject(SelectionSubject.element(larger.id))
    drag(canvas, (25, 25), (40, 40))
    assert (frame.x1, frame.y1) == (25, 25)
    assert (larger.x1, larger.y1) == (0, 0)


def test_resize_tool_edits_the_selected_border_and_never_moves_or_creates(scene):
    canvas, view, frame, feature, history = scene
    covering = _add_element(canvas, "cover_handle", (3, 18, 17, 32))
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    use_tool(canvas, "resize")
    before = set(canvas.elements_cache)

    canvas.handle_mouse_move(_mouse_move(10, 25))
    assert canvas._universal_resize_hover.subject == SelectionSubject.element(frame.id)
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor
    drag(canvas, (10, 25), (0, 25))
    assert frame.x1 == 0 and covering.x1 == 3
    assert history.stack.count() == 1

    # A drag that starts on the body only selects: no move, no new object.
    drag(canvas, (30, 30), (38, 38))
    assert (frame.x1, frame.y1, frame.x2, frame.y2) == (0, 10, 40, 40)
    assert set(canvas.elements_cache) == before
    assert history.stack.count() == 1
    assert history.undo().ok
    assert frame.x1 == 10


def test_select_tool_moves_by_the_border_instead_of_resizing(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "select")
    click(canvas, 25, 25)
    canvas.handle_mouse_move(_mouse_move(10, 25))
    assert canvas._universal_resize_hover is None
    drag(canvas, (10, 25), (20, 35))
    assert (frame.x1, frame.y1, frame.x2 - frame.x1) == (20, 20, 30)


def test_relation_tool_links_two_frames_without_moving_them(scene):
    canvas, view, frame, feature, history = scene
    target = _add_element(canvas, "target", (100, 100, 140, 140))
    use_tool(canvas, "relation")
    before = set(canvas.edges_map)

    drag(canvas, (25, 25), (120, 120))

    added = [canvas.edges_map[edge_id] for edge_id in set(canvas.edges_map) - before]
    assert len(added) == 1
    assert (added[0].source.id, added[0].target.id) == (frame.id, target.id)
    assert (frame.x1, frame.y1) == (10, 10)
    assert (target.x1, target.y1) == (100, 100)


def test_hand_pans_over_objects_without_selecting_or_moving(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "navigate")
    deltas = []
    view.pan_delta_signal.connect(deltas.append)
    canvas.handle_mouse_move(_mouse_move(25, 25))
    assert view.cursor().shape() == Qt.CursorShape.OpenHandCursor
    before = set(canvas.elements_cache)
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(45, 40))
    assert view.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    canvas.handle_mouse_release(_mouse_release(45, 40))
    assert deltas and (deltas[-1].x(), deltas[-1].y()) == (20, 15)
    assert (frame.x1, frame.y1) == (10, 10)
    assert set(canvas.elements_cache) == before
    assert canvas.selection_subject == SelectionSubject.none()
    assert history.stack.count() == 0

    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    key(canvas, Qt.Key.Key_Escape)
    assert canvas.interaction_policy.pan_point is None
    assert view.cursor().shape() == Qt.CursorShape.OpenHandCursor
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_move(60, 60))
    assert canvas.interaction_policy.pan_point is None
    assert len(deltas) == 1


def test_feature_handles_remain_visible_when_annotations_layer_is_hidden(scene, monkeypatch):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "select")
    click(canvas, 70, 70)
    use_tool(canvas, "resize")
    monkeypatch.setattr(view, "layer_visible", lambda layer: layer != "annotations")
    monkeypatch.setattr(view, "_layer_visible", lambda layer: layer != "annotations")
    painted = []
    original = view.element_renderer.draw_resize_handles
    def draw(painter, handles, **kwargs):
        painted.append(handles)
        return original(painter, handles, **kwargs)
    monkeypatch.setattr(view.element_renderer, "draw_resize_handles", draw)
    canvas.handle_mouse_move(_mouse_move(60, 70))
    assert view.resize_handles_layer == "features"
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor
    view.resize(300, 250)
    assert not view.grab().isNull()
    assert painted


@pytest.mark.parametrize("click_create", [False, True])
@pytest.mark.parametrize("shape", ["rect", "ellipse", "polygon"])
def test_create_override_stays_latched_after_key_release(scene, click_create, shape):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=click_create)
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, shape))
    before = set(canvas.elements_cache)
    key(canvas, Qt.Key.Key_C)
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    canvas.handle_mouse_press(_mouse_press(10, 10, Qt.KeyboardModifier.NoModifier))
    key(canvas, Qt.Key.Key_C, release=True)
    if shape == "polygon":
        canvas.handle_mouse_release(_mouse_release(10, 10))
        click(canvas, 35, 15)
        click(canvas, 25, 35)
        key(canvas, Qt.Key.Key_Return)
    else:
        canvas.handle_mouse_move(_mouse_drag_move(35, 35))
        canvas.handle_mouse_release(_mouse_release(35, 35))
    assert len(set(canvas.elements_cache) - before) == 1
    assert (frame.x1, frame.y1) == (10, 10)
    assert canvas._universal_creation_spec.shape == shape
    assert history.stack.count() == 1
    assert history.undo().ok
    assert set(canvas.elements_cache) == before


def test_ctrl_toggles_the_selection_set_and_never_starts_creation(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "select")
    ctrl = Qt.KeyboardModifier.ControlModifier
    key(canvas, Qt.Key.Key_Control, modifiers=ctrl)
    assert canvas.interaction_policy.override() == ""
    assert not canvas.interaction_policy.create_over
    assert canvas.interaction_policy.effective_mode == InteractionMode.SELECT


@pytest.mark.parametrize("shape", ["rect", "ellipse", "path"])
def test_experimental_click_draws_without_button_and_commits_once(scene, shape):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=True)
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, shape))
    before = set(canvas.elements_cache)
    click(canvas, 15, 15)
    assert canvas.selection_subject == SelectionSubject.none()
    assert canvas.element_controller.region_draft is not None
    assert history.stack.count() == 0
    for x, y in ((35, 15), (35, 35), (15, 35)) if shape == "path" else ((35, 35),):
        canvas.handle_mouse_move(_mouse_move(x, y))
    click(canvas, 15 if shape == "path" else 35, 35)
    assert len(set(canvas.elements_cache) - before) == 1
    assert canvas.element_controller.region_draft is None
    assert (frame.x1, frame.y1) == (10, 10)
    assert history.stack.count() == 1


def test_experimental_drag_edits_and_alt_click_selects(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=True)
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_subject == SelectionSubject.none()
    canvas.handle_mouse_move(_mouse_drag_move(50, 45))
    canvas.handle_mouse_release(_mouse_release(50, 45))
    assert (frame.x1, frame.y1) == (35, 30)
    assert canvas.element_controller.region_draft is None
    assert history.stack.count() == 1
    click(canvas, 70, 70, Qt.KeyboardModifier.AltModifier)
    assert canvas.selection_subject == SelectionSubject.feature(feature.id)
    assert canvas.element_controller.region_draft is None


def test_click_create_applies_to_the_universal_tool_only(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, "select", click_create=True)
    before = set(canvas.elements_cache)
    click(canvas, 25, 25)
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    assert canvas.element_controller.region_draft is None
    assert set(canvas.elements_cache) == before


@pytest.mark.parametrize("boundary", ["escape", "focus", "mode", "source"])
def test_sticky_creation_cancels_at_boundaries(scene, boundary):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=True)
    before = set(canvas.elements_cache)
    click(canvas, 15, 15)
    canvas.handle_mouse_move(_mouse_move(35, 35))
    if boundary == "escape":
        key(canvas, Qt.Key.Key_Escape)
    elif boundary == "focus":
        view.interaction_focus_lost.emit()
    elif boundary == "source":
        canvas.set_base_image(None)
    else:
        canvas.set_mode("select")
    assert canvas.element_controller.region_draft is None
    assert not canvas.interaction_policy.sticky
    assert history.stack.count() == 0
    assert set(canvas.elements_cache) == before


def test_click_create_switch_waits_for_an_unfinished_draft_and_keeps_the_tool(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=True)
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "ellipse"))
    click(canvas, 15, 15)
    assert not canvas.set_click_create(False)
    assert canvas.click_create
    key(canvas, Qt.Key.Key_Escape)
    assert canvas.set_click_create(False)
    assert not canvas.click_create
    assert canvas.mode == InteractionMode.UNIVERSAL
    assert canvas._universal_creation_spec.shape == "ellipse"


def test_shift_drag_starts_marquee_over_existing_object(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    canvas.handle_mouse_press(_mouse_press(15, 15, Qt.KeyboardModifier.ShiftModifier))
    canvas.handle_mouse_move(_mouse_drag_move(90, 90))
    assert canvas._object_marquee_session is not None
    canvas.handle_mouse_release(_mouse_release(90, 90))
    assert SelectionSubject.feature(feature.id) in canvas.selection_set
    assert (frame.x1, frame.y1) == (10, 10)
    assert history.stack.count() == 0


def test_overlap_cycle_previews_and_pins_next_drag(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    larger = _add_element(canvas, "large", (0, 0, 55, 55))
    canvas.handle_mouse_move(_mouse_move(25, 25))
    assert canvas.hover_element_id == frame.id
    key(canvas, Qt.Key.Key_BracketRight)
    assert canvas.hover_element_id == larger.id
    assert canvas.selection_subject == SelectionSubject.none()
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(40, 40))
    canvas.handle_mouse_release(_mouse_release(40, 40))
    assert larger.x1 == 15
    assert frame.x1 == 10


def test_double_click_does_not_start_relation_and_handle_does(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    _add_element(canvas, "target", (100, 100, 140, 140))
    click(canvas, 25, 25)
    canvas.handle_mouse_double_click(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert not canvas.edge_controller.relation_pending
    QTest.mouseClick(view.frame_relation_handle, Qt.MouseButton.LeftButton)
    assert canvas.edge_controller.relation_pending
    click(canvas, 120, 120)
    assert not canvas.edge_controller.relation_pending
    assert history.stack.count() == 1


def test_two_sticky_creations_release_workspace_ownership(qtbot):
    from test_selector_canvas_multiview_interaction import _system, _PointerEvent

    _window, canvas, workspace, _transform, _binding, router = _system()
    qtbot.addWidget(workspace)
    use_tool(canvas, click_create=True)
    view = workspace.primary_pane().canvas_view
    before = len(canvas.elements_cache)
    for offset in (0, 80):
        for x, y in ((15 + offset, 15), (55 + offset, 55)):
            view.mouse_press_signal.emit(_PointerEvent(x, y, pressed=True))
            view.mouse_release_signal.emit(_PointerEvent(x, y, pressed=False))
        assert router.gesture_owner_pane_id is None
        assert not canvas.interaction_policy.sticky
    assert len(canvas.elements_cache) == before + 2


@pytest.mark.parametrize("boundary", ["escape", "lost_release"])
def test_hand_pan_releases_workspace_ownership_when_physical_release_is_missing(qtbot, boundary):
    from test_selector_canvas_multiview_interaction import _system

    _window, canvas, workspace, _transform, _binding, router = _system()
    qtbot.addWidget(workspace)
    use_tool(canvas, "navigate")
    view = workspace.primary_pane().canvas_view
    view.mouse_press_signal.emit(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert canvas.interaction_policy.pan_point is not None
    assert canvas.input_binding.gesture_active
    assert router.gesture_owner_pane_id is not None
    if boundary == "escape":
        key(canvas, Qt.Key.Key_Escape)
    else:
        view.mouse_move_signal.emit(_mouse_move(40, 40))
    assert canvas.interaction_policy.pan_point is None
    assert router.gesture_owner_pane_id is None
    assert not canvas.input_binding.gesture_active
    assert canvas.can_switch_tool()


def test_reselecting_universal_preserves_sticky_draft(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas, click_create=True)
    click(canvas, 15, 15)
    draft_id = canvas.element_controller.region_draft.draft_id
    canvas.set_mode("universal")
    assert canvas.interaction_policy.sticky
    assert canvas.element_controller.region_draft.draft_id == draft_id
    click(canvas, 35, 35)
    assert canvas.element_controller.region_draft is None
    assert history.stack.count() == 1


def test_enter_finishes_override_without_rearming_next_click(scene):
    canvas, view, frame, feature, history = scene
    use_tool(canvas)
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "polygon"))
    key(canvas, Qt.Key.Key_C)
    click(canvas, 100, 20)
    key(canvas, Qt.Key.Key_C, release=True)
    click(canvas, 140, 20)
    click(canvas, 140, 50)
    key(canvas, Qt.Key.Key_Return)
    assert canvas.element_controller.region_draft is None
    click(canvas, 25, 25)
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    assert canvas.element_controller.region_draft is None


def test_tool_keys_leave_other_window_shortcuts_alone(scene, qtbot):
    from PySide6.QtGui import QKeySequence, QShortcut
    from PySide6.QtWidgets import QApplication

    canvas, view, frame, feature, history = scene
    use_tool(canvas, "create")
    voice = []
    shortcut = QShortcut(QKeySequence("V"), view)
    shortcut.activated.connect(lambda: voice.append(True))
    view.resize(300, 250)
    view.show()
    view.activateWindow()
    view.setFocus()
    QApplication.processEvents()
    QTest.keyClick(view, Qt.Key.Key_V)
    assert canvas.interaction_policy.override() == ""
    assert canvas.mode == InteractionMode.CREATE
    assert voice == [True]
