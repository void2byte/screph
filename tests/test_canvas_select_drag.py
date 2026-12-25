"""Click and held-button drag share SELECT without changing click semantics."""

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.interaction.frames.translation import (cancel_selection_translation)
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from test_canvas_frame_picking import _mark_dataset
from test_selector_canvas_selection_area_multi_selection import (
    _make_controller,
    _mouse_press,
    _mouse_drag_move,
    _mouse_move,
    _mouse_release,
)


@pytest.fixture
def scene(qtbot):
    canvas, view, frame, feature = _make_controller()
    qtbot.addWidget(view)
    canvas.set_dataset_object_display_mode("all")
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    canvas.mode = InteractionMode.SELECT
    return canvas, view, frame, feature, history


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_click_and_small_pointer_jitter_only_select(scene, kind):
    canvas, _view, frame, feature, history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    x = 70 if kind == "feature" else 20
    expected = SelectionSubject.feature(feature.id) if kind == "feature" else SelectionSubject.element(frame.id)
    canvas.handle_mouse_press(_mouse_press(x, x, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(x + 1, x))
    canvas.handle_mouse_release(_mouse_release(x + 1, x))
    assert canvas.selection_subject == expected
    assert frame.x1 == 10 and feature.geometry.x == 60
    assert frame.geometry_revision == 0
    assert history.stack.count() == 0
    assert canvas._selection_drag is None


def test_hover_publishes_once_and_plain_click_release_reuses_committed_scene(scene):
    canvas, _view, frame, _feature, _history = scene
    before = canvas._render_revision
    canvas.handle_mouse_move(_mouse_move(20, 20))
    assert canvas.hover_element_id == frame.id
    assert canvas._render_revision == before + 1
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    pressed = canvas._render_revision
    canvas.handle_mouse_release(_mouse_release(20, 20))
    assert canvas._render_revision == pressed
    assert canvas.selection_subject == SelectionSubject.element(frame.id)


@pytest.mark.parametrize("kind, expected_renders", [("element", 1), ("feature", 2)])
def test_press_reuses_synchronous_selection_render_and_updates_drag_hints(
    scene, kind, expected_renders,
):
    canvas, view, frame, feature, _history = scene
    # Model the application's synchronous selection owner: it publishes the
    # selected render in this signal callback, before press arms a drag.
    published = []

    def publish_selection(subject):
        published.append(subject)
        canvas.update_view()

    canvas.selection_subject_changed.connect(publish_selection)
    x = 70 if kind == "feature" else 20
    expected = (
        SelectionSubject.feature(feature.id)
        if kind == "feature" else SelectionSubject.element(frame.id)
    )
    before = canvas._render_revision
    canvas.handle_mouse_press(_mouse_press(x, x, Qt.KeyboardModifier.NoModifier))
    assert published == [expected]
    assert canvas.selection_subject == expected
    assert canvas._render_revision == before + expected_renders
    assert canvas._selection_drag is not None
    assert view.cursor_action_hint.controller is canvas
    assert view.frame_relation_handle.controller is canvas
    canvas.handle_mouse_release(_mouse_release(x, x))
    assert canvas._selection_drag is None


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_repeated_subject_press_keeps_render_fallback(scene, kind):
    canvas, _view, frame, feature, _history = scene
    x = 70 if kind == "feature" else 20
    canvas.handle_mouse_press(_mouse_press(x, x, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_release(_mouse_release(x, x))
    before = canvas._render_revision
    canvas.handle_mouse_press(_mouse_press(x, x, Qt.KeyboardModifier.NoModifier))
    assert canvas._render_revision == before + 1
    assert canvas._selection_drag is not None


def test_press_retries_rejected_selection_projection(scene, monkeypatch):
    canvas, view, frame, _feature, _history = scene
    original_apply = view.apply_render_snapshot
    attempts = []

    def apply(snapshot):
        attempts.append(snapshot.render_revision)
        if len(attempts) == 1:
            return False
        return original_apply(snapshot)

    monkeypatch.setattr(view, "apply_render_snapshot", apply)
    canvas.selection_subject_changed.connect(lambda _subject: canvas.update_view())
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))

    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    assert len(attempts) == 2
    assert view.projection_state().render_revision == attempts[-1]


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_select_drag_single_object_commits_once_and_supports_undo(scene, kind):
    canvas, _view, frame, feature, history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    x = 70 if kind == "feature" else 20
    canvas.handle_mouse_press(_mouse_press(x, x, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(x + 20, x + 10))
    canvas.handle_mouse_move(_mouse_drag_move(x + 25, x + 15))
    assert history.stack.count() == 0
    canvas.handle_mouse_release(_mouse_release(x + 25, x + 15))
    assert history.stack.count() == 1
    if kind == "feature":
        assert (feature.geometry.x, feature.geometry.y) == (85, 75)
        assert frame.x1 == 10
    else:
        assert (frame.x1, frame.y1) == (35, 25)
        assert feature.geometry.x == 60
    assert history.undo().ok
    assert canvas.elements_cache[frame.id].x1 == 10
    assert canvas.features_cache[feature.id].geometry.x == 60
    assert history.redo().ok


def test_group_click_clears_but_drag_moves_original_mixed_selection(scene):
    canvas, _view, frame, feature, history = scene
    _mark_dataset(frame)
    canvas.set_selection_set(element_ids=[frame.id], feature_ids=[feature.id])
    expected = canvas.selection_set
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_set == ()
    canvas.handle_mouse_move(_mouse_drag_move(40, 40))
    assert canvas.selection_set == expected
    canvas.handle_mouse_release(_mouse_release(40, 40))
    assert frame.x1 == 30 and feature.geometry.x == 80
    assert history.stack.count() == 1


@pytest.mark.parametrize("reason", ["focus", "escape", "source", "mode"])
@pytest.mark.parametrize("dragging", [False, True])
def test_pending_and_active_select_drag_cancel_without_commit(scene, reason, dragging):
    canvas, view, frame, _feature, history = scene
    _mark_dataset(frame)
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    if dragging:
        canvas.handle_mouse_move(_mouse_drag_move(40, 40))
        assert frame.x1 == 30
    if reason == "focus":
        view.interaction_focus_lost.emit()
    elif reason == "escape":
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        assert canvas.handle_object_marquee_key_event(event)
    elif reason == "source":
        canvas.set_base_image(None)
    else:
        canvas.set_mode("resize")
    canvas.handle_mouse_move(_mouse_drag_move(50, 50))
    canvas.handle_mouse_release(_mouse_release(50, 50))
    assert frame.x1 == 10
    assert history.stack.count() == 0
    assert canvas._selection_drag is None and canvas._selection_translation is None


@pytest.mark.parametrize("block", ["locked", "foreign", "layer"])
def test_dataset_remains_inspectable_when_drag_is_blocked(scene, block, monkeypatch):
    canvas, view, frame, _feature, history = scene
    _mark_dataset(frame)
    if block == "locked":
        canvas.locked_canvas_objects.add((SelectionSubject.element(frame.id).kind, frame.id))
    elif block == "foreign":
        image = QImage(100, 100, QImage.Format.Format_RGBA8888)
        image.fill(Qt.GlobalColor.white)
        canvas.set_image_source(CanvasImageSource(
            image=image, context=CanvasImageContext(
                source_image_sha256="current", raw_size_px={"w": 100, "h": 100}
            ),
        ))
        frame.properties["geometry_source_revision"] = "another-image"
    else:
        monkeypatch.setattr(view, "layer_locked", lambda layer: layer == "annotations")
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    canvas.handle_mouse_move(_mouse_drag_move(40, 40))
    canvas.handle_mouse_release(_mouse_release(40, 40))
    assert frame.x1 == 10
    assert history.stack.count() == 0


def test_threshold_uses_widget_pixels_and_hover_never_drags(scene):
    canvas, view, frame, _feature, history = scene
    view.scale_factor = 2.0
    canvas.handle_mouse_press(_mouse_press(40, 40, Qt.KeyboardModifier.NoModifier))
    distance = QApplication.startDragDistance()
    canvas.handle_mouse_move(_mouse_drag_move(40 + distance, 40))
    assert frame.x1 == 10 + round(distance / 2)
    assert cancel_selection_translation(canvas)
    canvas.handle_mouse_press(_mouse_press(40, 40, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_move(80, 80))
    canvas.handle_mouse_move(_mouse_drag_move(90, 90))
    canvas.handle_mouse_release(_mouse_release(90, 90))
    assert frame.x1 == 10 and history.stack.count() == 0


def test_shared_drag_updates_after_auto_pan_and_cancels_without_left_button(scene, monkeypatch):
    canvas, _view, frame, _feature, history = scene
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(40, 40))
    assert canvas.selection_auto_pan._drag_active()
    monkeypatch.setattr(canvas.selection_auto_pan, "_synthetic_event_from_cursor", lambda: _mouse_drag_move(50, 60))
    canvas.selection_auto_pan._dispatch_synthetic_drag_move()
    assert (frame.x1, frame.y1) == (40, 50)
    canvas.handle_mouse_move(_mouse_move(55, 65))
    assert (frame.x1, frame.y1) == (10, 10)
    assert not canvas.selection_auto_pan._drag_active()
    assert history.stack.count() == 0
