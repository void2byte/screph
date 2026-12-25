"""Ctrl+V places copies at the pointer; neighbouring borders keep the selected handles."""

import pytest
from PySide6.QtCore import Qt

import screen_selector.selector.ui.authoring.frames.keyboard as frame_keyboard
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.frames.picking import select_subject
from screen_selector.shared.enums import ResizeHandleType
from test_canvas_select_drag import scene as selection_scene
from test_selector_canvas_selection_area_multi_selection import (
    _add_element,
    _mouse_drag_move,
    _mouse_move,
    _mouse_press,
    _mouse_release,
)


@pytest.fixture
def scene(selection_scene):
    canvas, *rest = selection_scene
    canvas.set_mode("universal")
    return (canvas, *rest)


def _bounds(element):
    return element.x1, element.y1, element.x2, element.y2


def _focus(view, qtbot):
    view.show()
    view.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)


def _copies(canvas, original_ids):
    return [e for key, e in canvas.elements_cache.items() if key not in original_ids]


def test_ctrl_v_centres_the_copy_on_the_pointer(scene, qtbot, monkeypatch):
    canvas, view, frame, _feature, history = scene
    _focus(view, qtbot)
    select_subject(canvas, SelectionSubject.element(frame.id))
    qtbot.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    monkeypatch.setattr(frame_keyboard, "pointer_anchor", lambda _canvas: (200.0, 150.0))
    qtbot.keyClick(view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    (copy,) = _copies(canvas, {frame.id})
    # The 30×30 frame is centred on the pointer; the original is untouched.
    assert _bounds(copy) == (185, 135, 215, 165)
    assert _bounds(frame) == (10, 10, 40, 40)
    assert history.stack.count() == 1


def test_ctrl_v_outside_the_image_steps_five_pixels_from_each_copy(scene, qtbot, monkeypatch):
    canvas, view, frame, _feature, history = scene
    _focus(view, qtbot)
    select_subject(canvas, SelectionSubject.element(frame.id))
    qtbot.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    monkeypatch.setattr(frame_keyboard, "pointer_anchor", lambda _canvas: None)
    qtbot.keyClick(view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert sorted(_bounds(copy) for copy in _copies(canvas, {frame.id})) == [
        (15, 15, 45, 45),
        (20, 20, 50, 50),
    ]
    assert history.stack.count() == 2


def test_selected_frame_keeps_its_handle_on_a_shared_border(scene):
    canvas, view, frame, _feature, history = scene
    # A smaller neighbour shares the x=40 border, so it wins plain containment.
    neighbour = _add_element(canvas, "neighbour", (40, 20, 60, 50))
    select_subject(canvas, SelectionSubject.element(frame.id))
    for x in (40, 41, 38):
        canvas.handle_mouse_move(_mouse_move(x, 30))
        target = canvas._universal_resize_hover
        assert target.subject == SelectionSubject.element(frame.id), x
        assert target.handle == ResizeHandleType.MIDDLE_RIGHT
        handles = view.resize_handles_to_draw
        assert handles[ResizeHandleType.MIDDLE_RIGHT].center().x() == 40
        assert handles[ResizeHandleType.MIDDLE_RIGHT].center().y() == 25
    canvas.handle_mouse_press(_mouse_press(40, 30, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(45, 30))
    canvas.handle_mouse_release(_mouse_release(45, 30))
    canvas.finalize_pending_geometry_edit(trigger="test_resize")
    assert _bounds(frame) == (10, 10, 45, 40)
    assert _bounds(neighbour) == (40, 20, 60, 50)
    assert history.stack.count() == 1


def test_clearly_closer_border_takes_the_pointer_from_the_selected_frame(scene):
    canvas, view, frame, _feature, _history = scene
    neighbour = _add_element(canvas, "neighbour", (46, 20, 70, 50))
    select_subject(canvas, SelectionSubject.element(frame.id))
    canvas.handle_mouse_move(_mouse_move(46, 30))
    target = canvas._universal_resize_hover
    assert target.subject == SelectionSubject.element(neighbour.id)
    assert target.handle == ResizeHandleType.MIDDLE_LEFT
    # The drawn handles belong to the frame the pointer would resize.
    assert view.resize_handles_to_draw[ResizeHandleType.MIDDLE_LEFT].center().x() == 46
    # Four pixels from the selected border and two from the neighbour: ambiguous.
    canvas.handle_mouse_move(_mouse_move(44, 30))
    assert canvas._universal_resize_hover.subject == SelectionSubject.element(frame.id)


def test_without_selection_the_nearest_border_wins_between_frames(scene):
    canvas, _view, frame, _feature, _history = scene
    large = _add_element(canvas, "large", (45, 10, 95, 60))
    # Outside both frames: 4 px from the small frame, 1 px from the large one.
    canvas.handle_mouse_move(_mouse_move(44, 30))
    target = canvas._universal_resize_hover
    assert target.subject == SelectionSubject.element(large.id)
    assert target.handle == ResizeHandleType.MIDDLE_LEFT
    canvas.handle_mouse_move(_mouse_move(41, 30))
    assert canvas._universal_resize_hover.subject == SelectionSubject.element(frame.id)
