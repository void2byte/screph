"""Universal gestures share existing frame geometry, selection and relation owners."""

import pytest
from types import SimpleNamespace
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter, QPixmap
from PySide6.QtWidgets import QMenu
from PySide6.QtTest import QTest

from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.application.creation_tools import CreationIntent, creation_spec
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.shared.enums import InteractionMode, ResizeHandleType
from test_canvas_select_drag import scene as selection_scene
from test_canvas_frame_picking import _mark_dataset
from test_selector_canvas_selection_area_multi_selection import (
    _add_element, _mouse_press, _mouse_release, _mouse_move, _mouse_drag_move,
)
from test_selector_tools_panel import ToolsPanel
from test_selector_canvas_multiview_interaction import _system, _PointerEvent


@pytest.fixture
def scene(selection_scene):
    canvas, *rest = selection_scene
    canvas.set_mode("universal")
    return (canvas, *rest)


def _press(x, y):
    return _mouse_press(x, y, Qt.KeyboardModifier.NoModifier)


def _start_relation(canvas, x, y):
    canvas.handle_mouse_press(_press(x, y))
    canvas.handle_mouse_release(_mouse_release(x, y))
    QTest.mouseClick(canvas.view.frame_relation_handle, Qt.MouseButton.LeftButton)


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_interior_click_drag_keeps_single_history_entry(scene, kind):
    canvas, view, frame, feature, history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    x = 70 if kind == "feature" else 25
    expected = SelectionSubject.feature(feature.id) if kind == "feature" else SelectionSubject.element(frame.id)
    canvas.handle_mouse_move(_mouse_move(x, x))
    assert view.resize_handles_to_draw is None
    canvas.handle_mouse_press(_press(x, x))
    assert canvas.selection_subject == expected
    canvas.handle_mouse_move(_mouse_drag_move(x + 20, x + 10))
    canvas.handle_mouse_release(_mouse_release(x + 20, x + 10))
    assert history.stack.count() == 1
    assert canvas.mode == InteractionMode.UNIVERSAL
    assert history.undo().ok
    assert canvas.elements_cache[frame.id].x1 == 10
    assert canvas.features_cache[feature.id].geometry.x == 60


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_boundary_hover_and_drag_resize_unselected_frame(scene, kind):
    canvas, view, frame, feature, history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    x, y = (60, 70) if kind == "feature" else (10, 25)
    canvas.handle_mouse_move(_mouse_move(x, y))
    assert canvas.selection_subject == SelectionSubject.none()
    assert ResizeHandleType.MIDDLE_LEFT in view.resize_handles_to_draw
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor
    canvas.handle_mouse_press(_press(x, y))
    canvas.handle_mouse_move(_mouse_drag_move(x - 15, y))
    canvas.handle_mouse_release(_mouse_release(x - 15, y))
    canvas.finalize_pending_geometry_edit(trigger="test_resize")
    assert feature.geometry.x == 45 if kind == "feature" else frame.x1 == -5
    assert history.stack.count() == 1
    assert history.undo().ok


@pytest.mark.parametrize("cancel", ["escape", "focus", "source", "mode"])
@pytest.mark.parametrize("feature_frame", [False, True])
def test_interrupted_resize_rolls_back_preview(scene, cancel, feature_frame):
    canvas, view, frame, feature, history = scene
    x, y = (60, 70) if feature_frame else (10, 25)
    canvas.handle_mouse_press(_press(x, y))
    canvas.handle_mouse_move(_mouse_drag_move(x - 15, y))
    if cancel == "escape":
        assert canvas.handle_object_marquee_key_event(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    elif cancel == "focus":
        view.interaction_focus_lost.emit()
    elif cancel == "source":
        canvas.set_base_image(QPixmap.fromImage(QImage(100, 100, QImage.Format.Format_RGB32)))
    else:
        canvas.set_mode("select")
    assert frame.x1 == 10 and feature.geometry.x == 60
    assert canvas._universal_resize_target is None
    assert history.stack.count() == 0


def test_relation_handle_keeps_relation_armed_then_click_commits_once(scene):
    canvas, view, frame, _feature, history = scene
    target = _add_element(canvas, "target", (100, 100, 140, 140))
    canvas.edge_controller.set_relation_type(EdgeType.ASSOCIATION)
    _start_relation(canvas, 25, 25)
    assert canvas.edge_controller.relation_pending
    assert not canvas.graph_manager.edge_objects
    assert history.stack.count() == 0
    canvas.handle_mouse_move(_mouse_move(120, 120))
    assert canvas.hover_element_id == target.id
    assert view.resize_handles_to_draw is None
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    canvas.handle_mouse_press(_press(120, 120))
    canvas.handle_mouse_release(_mouse_release(120, 120))
    assert not canvas.edge_controller.relation_pending
    edges = list(canvas.graph_manager.edge_objects.values())
    assert len(edges) == 1
    assert edges[0].source.id == frame.id
    assert edges[0].target.id == target.id
    assert history.stack.count() == 1
    assert history.undo().ok
    assert not canvas.graph_manager.edge_objects


@pytest.mark.parametrize("cancel", ["escape", "focus", "source", "mode", "right"])
def test_pending_relation_can_be_cancelled_without_editing_frames(scene, cancel):
    canvas, view, frame, feature, history = scene
    _start_relation(canvas, 25, 25)
    if cancel == "escape":
        assert canvas.handle_object_marquee_key_event(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    elif cancel == "focus":
        view.interaction_focus_lost.emit()
    elif cancel == "source":
        canvas.set_base_image(None)
    elif cancel == "mode":
        canvas.set_mode("select")
    else:
        event = _PointerEvent(25, 25, pressed=True, button=Qt.MouseButton.RightButton)
        canvas.handle_mouse_press(event)
    assert not canvas.edge_controller.relation_pending
    assert history.stack.count() == 0
    assert frame.x1 == 10 and feature.geometry.x == 60


def test_double_click_outside_frame_never_starts_relation(scene):
    canvas, _view, _frame, _feature, _history = scene
    canvas.handle_mouse_double_click(_press(43, 25))
    assert not canvas.edge_controller.relation_pending


@pytest.mark.parametrize("feature_frame", [False, True])
@pytest.mark.parametrize("change", ["hide", "lock"])
def test_hiding_or_locking_resized_frame_preserves_original_geometry(scene, feature_frame, change):
    canvas, view, frame, feature, history = scene
    x, y = (60, 70) if feature_frame else (10, 25)
    canvas.handle_mouse_press(_press(x, y))
    canvas.handle_mouse_move(_mouse_drag_move(x - 15, y))
    kind, item = ("feature", feature) if feature_frame else ("element", frame)
    if change == "lock":
        canvas.set_object_locked(kind, item.id, True)
    elif feature_frame:
        canvas.set_feature_visibility([item.id], False)
    else:
        canvas.set_element_visibility([item.id], False)
    assert frame.x1 == 10 and feature.geometry.x == 60
    assert canvas._universal_resize_target is None
    assert view.resize_handles_to_draw is None
    assert history.stack.count() == 1  # Only the visibility/lock change.


def test_qt_relation_handle_routes_through_existing_relation_owner(scene, qtbot):
    canvas, view, _frame, _feature, _history = scene
    target = _add_element(canvas, "target", (100, 100, 140, 140))
    view.resize(200, 200)
    view.show()
    canvas.update_view()
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(25, 25))
    qtbot.mouseClick(view.frame_relation_handle, Qt.MouseButton.LeftButton)
    assert canvas.edge_controller.relation_pending
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(120, 120))
    assert not canvas.edge_controller.relation_pending
    assert next(iter(canvas.graph_manager.edge_objects.values())).target.id == target.id


def test_plain_selection_release_restores_relation_handle_without_scene_render(scene, qtbot):
    canvas, view, frame, _feature, history = scene
    view.resize(200, 200)
    view.show()
    canvas.update_view()
    handle = view.frame_relation_handle
    assert not handle.isVisible()

    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(25, 25))
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    assert canvas._selection_drag is not None
    assert not handle.isVisible()
    pressed_revision = canvas._render_revision

    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(25, 25))
    assert canvas._selection_drag is None
    assert handle.isVisible()
    assert canvas._render_revision == pressed_revision
    assert history.stack.count() == 0


def test_interrupted_relation_drag_clears_handle_press_state(scene, qtbot):
    canvas, view, _frame, _feature, history = scene
    view.resize(200, 200)
    view.show()
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=QPoint(25, 25))
    handle = view.frame_relation_handle
    qtbot.mousePress(handle, Qt.MouseButton.LeftButton)
    assert canvas.edge_controller.relation_pending
    assert handle.press_point is not None
    view.interaction_focus_lost.emit()
    assert not canvas.edge_controller.relation_pending
    assert handle.press_point is None
    assert not handle.isDown()
    assert history.stack.count() == 0
    qtbot.mouseClick(handle, Qt.MouseButton.LeftButton)
    assert canvas.edge_controller.relation_pending


@pytest.mark.parametrize("mode,feature", [("create_polygon", False), ("create_feature_polygon", True)])
def test_qt_double_click_finishes_polygon_without_starting_another(scene, qtbot, mode, feature):
    canvas, view, _frame, _feature, _history = scene
    view.resize(240, 240)
    view.show()
    canvas.set_mode(mode)
    owner = canvas.feature_controller if feature else canvas.element_controller
    items = canvas.features_cache if feature else canvas.elements_cache
    before = len(items)
    for point in (QPoint(100, 50), QPoint(160, 50), QPoint(160, 110)):
        qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
    assert owner.is_creating_polygon
    qtbot.mouseDClick(view, Qt.MouseButton.LeftButton, pos=QPoint(160, 110))
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(160, 110))
    assert not owner.is_creating_polygon
    assert owner.region_draft is None
    assert len(items) == before + 1


@pytest.mark.parametrize("bind_dataset", [False, True])
def test_universal_relation_uses_dataset_target_warning(scene, monkeypatch, qtbot, bind_dataset):
    from screen_selector.selector.ui.dataset_area_relation_warning import DatasetAreaRelationWarning

    canvas, view, frame, _feature, history = scene
    _mark_dataset(frame)
    _add_element(canvas, "target", (100, 100, 140, 140))
    calls = []
    def choose(dialog):
        qtbot.addWidget(dialog)
        calls.append(True)
        view.interaction_focus_lost.emit()
        (dialog.dataset_button if bind_dataset else dialog.image_button).click()
        return dialog.result()
    monkeypatch.setattr(DatasetAreaRelationWarning, "exec", choose)
    _start_relation(canvas, 25, 25)
    canvas.handle_mouse_press(_press(120, 120))
    assert calls == [True]
    assert history.stack.count() == 1
    edge = next(iter(canvas.graph_manager.edge_objects.values()))
    assert edge.source.kind.value == ("dataset_model" if bind_dataset else "element")
    assert not canvas.edge_controller.relation_pending


def test_universal_repeat_keeps_mode_and_direct_tool_choices_available(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.set_mode("create_ellipse")
    palette = panel.create_canvas_tool_palette()
    modes = []
    panel.mode_changed.connect(modes.append)
    qtbot.mouseClick(panel.mode_buttons["universal"], Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert modes == ["universal"]
    assert panel.mode_actions["universal"].isChecked()
    assert panel.mode_actions["select"].isEnabled()
    assert panel.creation_intent_combo.isEnabled()
    assert palette.intent_button.isEnabled()
    assert not palette.intent_button.isChecked()
    assert panel.shape_actions["rect"].isEnabled()
    assert panel.creation_intent_actions[CreationIntent.ELEMENT].isChecked()
    panel.select_creation_shape("polygon")
    assert panel.current_creation_spec().shape == "polygon"
    assert modes == ["universal"]
    assert panel.select_creation_intent(CreationIntent.SELECTION_AREA)
    assert panel.current_creation_spec().intent == CreationIntent.SELECTION_AREA
    assert panel.current_creation_spec().shape == "rect"
    assert modes == ["universal"]
    panel.relation_type_actions[EdgeType.ASSOCIATION].trigger()
    assert panel.relation_type() == EdgeType.ASSOCIATION
    assert modes == ["universal"]
    palette.buttons["universal"].click()
    assert modes == ["universal", "universal"]
    assert panel.creation_intent_combo.isEnabled()
    assert panel.mode_actions["universal"].isChecked()
    assert panel.mode_actions["select"].isEnabled()


def test_universal_options_reuse_frame_actions_without_selection(scene):
    from screen_selector.selector.ui.authoring.frames.tool_controls import CanvasToolOptionsAdapter

    canvas, _view, frame, _feature, _history = scene
    adapter = CanvasToolOptionsAdapter(SimpleNamespace(canvas_controller=canvas))
    menu = QMenu()
    adapter.populate(menu)
    create_over = next(action for action in menu.actions() if action.objectName() == "UniversalCreateOver")
    create_over.trigger()
    assert canvas._universal_create_over
    canvas.set_universal_create_over(False)
    geometry = next(action for action in menu.actions() if action.objectName() == "frameAction_geometry")
    assert not geometry.isEnabled()
    snap = next(action for action in menu.actions() if action.objectName() == "UniversalOption_snap")
    snap.trigger()
    assert canvas.frame_action_state.snap

    canvas.handle_mouse_press(_press(25, 25))
    canvas.handle_mouse_release(_mouse_release(25, 25))
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    menu.clear()
    adapter.populate(menu)
    geometry = next(action for action in menu.actions() if action.objectName() == "frameAction_geometry")
    assert geometry.isEnabled()


def test_universal_empty_drag_creates_selected_shape(scene):
    canvas, _view, _frame, _feature, history = scene
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "ellipse"))
    before = set(canvas.elements_cache)
    canvas.handle_mouse_press(_press(100, 20))
    canvas.handle_mouse_move(_mouse_drag_move(140, 50))
    canvas.handle_mouse_release(_mouse_release(140, 50))
    created = set(canvas.elements_cache) - before
    assert len(created) == 1
    assert canvas.elements_cache[created.pop()].geometry_v1.kind.value == "ellipse"
    assert canvas.mode == InteractionMode.UNIVERSAL
    assert history.stack.count() == 1


def test_universal_create_over_preempts_existing_frame_once(scene):
    canvas, _view, frame, _feature, history = scene
    before = set(canvas.elements_cache)
    canvas.set_universal_create_over(True)
    canvas.handle_mouse_press(_press(15, 15))
    canvas.handle_mouse_move(_mouse_drag_move(35, 35))
    canvas.handle_mouse_release(_mouse_release(35, 35))
    assert len(set(canvas.elements_cache) - before) == 1
    assert frame.x1 == 10 and frame.y1 == 10
    assert not canvas._universal_create_over
    assert history.stack.count() == 1


def test_universal_polygon_keeps_draft_when_next_vertex_is_inside_frame(scene):
    canvas, _view, frame, _feature, history = scene
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "polygon"))
    before = set(canvas.elements_cache)
    for x, y in ((100, 20), (25, 25), (100, 70)):
        canvas.handle_mouse_press(_press(x, y))
        canvas.handle_mouse_release(_mouse_release(x, y))
    assert canvas.element_controller.is_creating_polygon
    assert frame.x1 == 10 and frame.y1 == 10
    canvas.handle_mouse_double_click(_press(100, 70))
    assert not canvas.edge_controller.relation_pending
    assert len(set(canvas.elements_cache) - before) == 1
    assert history.stack.count() == 1


def test_universal_armed_creation_can_be_cancelled_without_losing_shape(scene):
    canvas, _view, frame, _feature, history = scene
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "ellipse"))
    canvas.set_universal_create_over(True)
    canvas.handle_frame_key_event(QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
    ))
    assert not canvas._universal_create_over
    canvas.handle_mouse_press(_press(25, 25))
    canvas.handle_mouse_release(_mouse_release(25, 25))
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    assert canvas._universal_creation_spec.shape == "ellipse"
    assert history.stack.count() == 0


@pytest.mark.parametrize("boundary", ["focus", "source", "mode"])
def test_universal_polygon_draft_clears_at_boundary(scene, boundary):
    canvas, view, _frame, _feature, history = scene
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "polygon"))
    canvas.set_universal_create_over(True)
    canvas.handle_mouse_press(_press(100, 20))
    canvas.handle_mouse_release(_mouse_release(100, 20))
    assert canvas.element_controller.is_creating_polygon
    if boundary == "focus":
        view.interaction_focus_lost.emit()
    elif boundary == "source":
        canvas.set_base_image(QPixmap.fromImage(QImage(200, 200, QImage.Format.Format_RGB32)))
    else:
        canvas.set_mode("select")
    assert canvas.element_controller.region_draft is None
    assert canvas._universal_creation_mode is None
    assert not canvas._universal_create_over
    assert history.stack.count() == 0


def test_universal_feature_ellipse_uses_selected_intent(scene):
    canvas, _view, _frame, _feature, history = scene
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.FEATURE_REGION, "ellipse"))
    before = set(canvas.features_cache)
    canvas.handle_mouse_press(_press(100, 20))
    canvas.handle_mouse_move(_mouse_drag_move(140, 50))
    canvas.handle_mouse_release(_mouse_release(140, 50))
    assert len(set(canvas.features_cache) - before) == 1
    assert canvas.mode == InteractionMode.UNIVERSAL
    assert history.stack.count() == 1


def test_universal_shift_drag_keeps_selection_marquee(scene):
    canvas, _view, _frame, _feature, history = scene
    canvas.handle_mouse_press(_mouse_press(
        100, 20, Qt.KeyboardModifier.ShiftModifier
    ))
    assert canvas.interaction_policy.pending is not None
    canvas.handle_mouse_move(_mouse_drag_move(140, 50))
    assert canvas._object_marquee_session is not None
    canvas.handle_mouse_release(_mouse_release(140, 50))
    assert canvas._object_marquee_session is None
    assert history.stack.count() == 0


def test_universal_magnetic_draft_keeps_owner_and_escape_cancels(qtbot):
    _window, canvas, workspace, _transform, _binding, router = _system()
    qtbot.addWidget(workspace)
    image = QImage(80, 60, QImage.Format.Format_RGBA8888)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.fillRect(25, 0, 55, 60, QColor("black"))
    painter.end()
    canvas.set_base_image(QPixmap.fromImage(image))
    canvas.set_mode("universal")
    canvas.set_universal_creation_spec(creation_spec(CreationIntent.ELEMENT, "magnetic_path"))
    view = workspace.primary_pane().canvas_view
    view.mouse_press_signal.emit(_PointerEvent(15, 20, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(15, 20, pressed=False))
    assert canvas.element_controller.magnetic_lasso_session is not None
    assert canvas.magnetic_lasso_active()
    assert router.gesture_kind == "magnetic_lasso"
    key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    assert canvas.handle_magnetic_lasso_key_event(key)
    assert canvas.element_controller.magnetic_lasso_session is None
    assert canvas.mode == InteractionMode.UNIVERSAL


def test_relation_handle_keeps_multiview_lease_until_cancel(qtbot):
    _window, canvas, workspace, _transform, _binding, router = _system()
    qtbot.addWidget(workspace)
    _add_element(canvas, "source", (10, 10, 70, 70))
    canvas.set_mode("universal")
    view = workspace.pane("primary").canvas_view
    event = _PointerEvent(35, 35, pressed=True)
    view.mouse_press_signal.emit(event)
    view.mouse_release_signal.emit(_PointerEvent(35, 35, pressed=False))
    QTest.mouseClick(view.frame_relation_handle, Qt.MouseButton.LeftButton)
    assert canvas.edge_controller.relation_pending
    assert router.gesture_kind == "relation"
    assert router.gesture_owner_pane_id == "primary"
    view.interaction_focus_lost.emit()
    assert router.gesture_owner_pane_id is None
    assert not canvas.edge_controller.relation_pending
