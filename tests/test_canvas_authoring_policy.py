"""Behavioral regressions for shared Canvas authoring policy."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage

from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.ui.canvas.interaction.frames.picking import (subjects_at_point, choose_at_point)
from screen_selector.selector.ui.canvas.interaction.frames.translation import (cancel_selection_translation)
from screen_selector.shared.enums import InteractionMode
from test_selector_canvas_selection_area_multi_selection import (
    _make_controller,
    _add_element,
    _mouse_press,
    _mouse_drag_move,
    _mouse_release,
)


@pytest.fixture
def scene(qtbot):
    result = _make_controller()
    qtbot.addWidget(result[1])
    return result


def test_hidden_layer_never_participates_in_modified_or_plain_selection(monkeypatch, scene):
    canvas, view, element, feature = scene
    feature.geometry.bbox = {"x": 10, "y": 10, "w": 30, "h": 30}
    original = view.layer_visible
    monkeypatch.setattr(
        view,
        "layer_visible",
        lambda layer: False if layer == "features" else original(layer),
    )
    assert subjects_at_point(canvas, QPointF(20, 20), objects_only=True) == (
        SelectionSubject.element(element.id),
    )
    canvas.handle_mouse_press(_mouse_press(20, 20))
    assert canvas.selection_set == (SelectionSubject.element(element.id),)


def test_overlap_cycle_and_outline_policy_reach_underlying_objects(scene):
    canvas, _view, element, _feature = scene
    other = _add_element(canvas, "2", (10, 10, 40, 40))
    pos = QPointF(25, 25)
    first = choose_at_point(canvas, pos, cycle=True)
    second = choose_at_point(canvas, pos, cycle=True)
    assert {first.id, second.id} == {element.id, other.id}
    assert choose_at_point(canvas, pos, cycle=True) == first
    canvas.select_region_outlines = True
    assert subjects_at_point(canvas, pos, objects_only=True) == ()
    assert len(subjects_at_point(canvas, QPointF(11, 25), objects_only=True)) == 2


def test_mixed_move_has_one_undo_and_cancel_restores_both_kinds(scene):
    canvas, _view, element, feature = scene
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    canvas.set_selection_set(
        element_ids=[element.id], feature_ids=[feature.id], reason="test"
    )
    canvas.mode = InteractionMode.MOVE
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(30, 40))
    canvas.handle_mouse_release(_mouse_release(30, 40))
    assert (
        canvas.elements_cache[element.id].x1,
        canvas.elements_cache[element.id].y1,
    ) == (20, 30)
    assert (
        canvas.features_cache[feature.id].geometry.x,
        canvas.features_cache[feature.id].geometry.y,
    ) == (70, 80)
    assert history.stack.count() == 1
    assert history.undo().ok
    assert canvas.elements_cache[element.id].x1 == 10
    assert canvas.features_cache[feature.id].geometry.x == 60
    assert history.redo().ok
    canvas.handle_mouse_press(_mouse_press(25, 35, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(45, 45))
    assert cancel_selection_translation(canvas)
    assert canvas.elements_cache[element.id].x1 == 20
    assert canvas.features_cache[feature.id].geometry.x == 70
    assert history.stack.count() == 1


def test_locked_mixed_member_blocks_whole_move(scene):
    canvas, _view, element, feature = scene
    canvas.set_selection_set(
        element_ids=[element.id], feature_ids=[feature.id], reason="test"
    )
    canvas.locked_canvas_objects.add(
        (SelectionSubject.feature(feature.id).kind, feature.id)
    )
    canvas.mode = InteractionMode.MOVE
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(40, 40))
    canvas.handle_mouse_release(_mouse_release(40, 40))
    assert element.x1 == 10 and feature.geometry.x == 60


def test_foreign_source_can_be_selected_but_not_edited(scene):
    canvas, _view, element, feature = scene
    image = QImage(100, 100, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.white)
    canvas.set_image_source(
        CanvasImageSource(
            image=image,
            context=CanvasImageContext(
                source_image_sha256="current", raw_size_px={"w": 100, "h": 100}
            ),
        )
    )
    element.properties["geometry_source_revision"] = "previous"
    feature.properties["geometry_source_revision"] = "previous"
    assert canvas.is_element_visible(element.id)
    assert not canvas.begin_geometry_edit(element.id)
    assert not canvas.feature_controller.policy._feature_mutation_allowed(
        feature, "move_feature"
    )
    assert canvas.last_authoring_block_reason


def test_pane_focus_loss_cancels_mixed_preview_without_history(scene):
    canvas, view, element, feature = scene
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    canvas.set_selection_set(
        element_ids=[element.id], feature_ids=[feature.id], reason="test"
    )
    canvas.mode = InteractionMode.MOVE
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(40, 40))
    view.interaction_focus_lost.emit()
    assert element.x1 == 10 and feature.geometry.x == 60
    assert canvas._selection_translation is None
    assert history.stack.count() == 0


def test_explicit_contents_option_translates_selected_descendant_only_once(scene):
    canvas, _view, element, feature = scene
    canvas.main_window_logic.project_undo_service = ProjectUndoService(
        project_generation=0
    )
    child = _add_element(canvas, "2", (20, 20, 30, 30))
    child.parent_id = element.id
    feature.owner_element_id = element.id
    canvas.move_selection_contents = True
    canvas.set_selection_set(
        element_ids=[element.id, child.id], feature_ids=[feature.id], reason="test"
    )
    canvas.mode = InteractionMode.MOVE
    canvas.handle_mouse_press(_mouse_press(15, 15, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(25, 25))
    canvas.handle_mouse_release(_mouse_release(25, 25))
    assert element.x1 == 20 and child.x1 == 30 and feature.geometry.x == 70
