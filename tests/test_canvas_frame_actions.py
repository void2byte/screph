"""Behavioral contracts for shared frame gestures and commands."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QLineEdit, QMenu

from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.authoring.frames.attention import (isolate)
from screen_selector.selector.ui.authoring.frames.clipboard import (capture_frames, paste_frames)
from screen_selector.selector.ui.authoring.frames.geometry import (arrange, nudge)
from screen_selector.selector.ui.authoring.frames.geometry_dialog import (FrameGeometryDialog)
from screen_selector.selector.ui.authoring.frames.menu import (add_frame_actions)
from screen_selector.selector.ui.authoring.frames.relations import (begin_chain, begin_repoint)
from screen_selector.selector.ui.canvas.interaction.frames.constraints import (resized_rect)
from screen_selector.shared.enums import ResizeHandleType
from test_canvas_select_drag import scene
from test_canvas_frame_picking import _mark_dataset
from test_selector_canvas_selection_area_multi_selection import (
    _add_element,
    _mouse_press,
    _mouse_release,
    _mouse_move,
    _mouse_drag_move,
)


@pytest.mark.parametrize("dataset", [False, True])
def test_tiny_frame_interior_moves_in_universal(scene, dataset):
    canvas, view, frame, feature, history = scene
    frame.x2, frame.y2 = 22, 22
    if dataset:
        _mark_dataset(frame)
    canvas.set_mode("universal")
    canvas.handle_mouse_move(_mouse_move(16, 16))
    assert canvas._universal_resize_hover is None
    canvas.handle_mouse_press(_mouse_press(16, 16, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(36, 26))
    canvas.handle_mouse_release(_mouse_release(36, 26))
    assert (frame.x1, frame.y1, frame.x2, frame.y2) == (30, 20, 42, 32)
    assert history.stack.count() == 1


def test_double_click_keeps_selected_frame_without_starting_relation(scene):
    canvas, view, frame, feature, history = scene
    outer = _add_element(canvas, "outer", (0, 0, 50, 50))
    canvas.set_mode("universal")
    for _ in range(2):
        canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
        canvas.handle_mouse_release(_mouse_release(25, 25))
    assert canvas.selection_subject.id == outer.id
    before_geometry = (outer.x1, outer.y1, outer.x2, outer.y2)
    before_history = history.stack.count()
    canvas.handle_mouse_double_click(
        _mouse_press(25, 25, Qt.KeyboardModifier.NoModifier)
    )
    assert canvas.selection_subject.id == outer.id
    assert canvas.edge_controller.drag_edge_start_subject is None
    assert (outer.x1, outer.y1, outer.x2, outer.y2) == before_geometry
    assert history.stack.count() == before_history


def test_numeric_preview_cancel_and_commit_are_atomic(scene, qtbot):
    canvas, view, frame, feature, history = scene
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )
    dialog = FrameGeometryDialog(canvas, subjects)
    qtbot.addWidget(dialog)
    dialog.fields["x"].setValue(30)
    assert frame.x1 == 30 and feature.geometry.x == 80
    assert history.stack.count() == 0
    dialog.reject()
    assert frame.x1 == 10 and feature.geometry.x == 60
    dialog = FrameGeometryDialog(canvas, subjects)
    qtbot.addWidget(dialog)
    dialog.fields["x"].setValue(35)
    dialog.accept()
    assert history.stack.count() == 1
    assert history.undo().ok
    assert canvas.elements_cache[frame.id].x1 == 10
    assert canvas.features_cache[feature.id].geometry.x == 60


def test_group_alignment_preserves_source_and_supports_undo(scene):
    canvas, view, frame, feature, history = scene
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )
    source = feature.geometry.source_revision
    assert arrange(canvas, subjects, "left")
    assert feature.geometry.x == 10
    assert feature.geometry.source_revision == source
    assert feature.geometry.geometry_revision == 1
    assert frame.geometry_revision == 0
    assert history.undo().ok
    assert canvas.features_cache[feature.id].geometry.x == 60


def test_blocked_group_is_not_partially_moved(scene):
    canvas, view, frame, feature, history = scene
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )
    canvas.set_object_locked("feature", feature.id, True)
    count = history.stack.count()
    assert not nudge(canvas, subjects, 10, 0)
    assert frame.x1 == 10 and feature.geometry.x == 60
    assert history.stack.count() == count


def test_copy_creates_new_identities_without_receipts_or_assets(scene):
    canvas, view, frame, feature, history = scene
    _mark_dataset(frame)
    frame.properties["learning_dataset_receipt"] = {"private": "must not clone"}
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )
    clipboard = capture_frames(canvas, subjects)
    copies = paste_frames(canvas, clipboard)
    assert len(copies) == 2 and set(copies).isdisjoint(subjects)
    copied = canvas.elements_cache[copies[0].id]
    assert copied.uuid_val != frame.uuid_val
    # A copy over its visible original steps 5 px right and down.
    assert (copied.x1, copied.y1) == (15, 15)
    assert "learning_dataset_receipt" not in copied.properties
    assert copied.image_series == []
    assert canvas.features_cache[copies[1].id].asset_ref == ""
    assert history.stack.count() == 1
    assert history.undo().ok
    assert len(canvas.elements_cache) == 1 and len(canvas.features_cache) == 1


def test_isolation_preserves_individual_visibility(scene):
    canvas, view, frame, feature, history = scene
    subject = SelectionSubject.element(frame.id)
    isolate(canvas, (subject,))
    assert canvas.visible_features_map() == {}
    assert frame.id in canvas.visible_elements_map()
    canvas.hidden_feature_ids.add(feature.id)
    isolate(canvas, ())
    assert feature.id not in canvas.visible_features_map()
    assert frame.id in canvas.visible_elements_map()


def test_chain_keeps_source_and_repoint_reuses_existing_edge(scene):
    canvas, view, frame, feature, history = scene
    target = _add_element(canvas, "next", (110, 110, 140, 140))
    canvas.edge_controller.set_relation_type(EdgeType.ASSOCIATION)
    start = SelectionSubject.element(frame.id)
    begin_chain(canvas, start)
    canvas.handle_mouse_press(_mouse_press(70, 70, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_release(_mouse_release(70, 70))
    assert canvas.edge_controller.relation_pending
    assert canvas.edge_controller.drag_edge_start_subject == start
    canvas.handle_mouse_press(_mouse_press(120, 120, Qt.KeyboardModifier.NoModifier))
    assert len(canvas.edges_map) == 2
    edge = next(iter(canvas.edges_map.values()))
    assert begin_repoint(canvas, edge.id, "target")
    other = _add_element(canvas, "other", (160, 160, 190, 190))
    # Adding a frame changes relation revision; re-arm against that current graph.
    assert begin_repoint(canvas, edge.id, "target")
    canvas.handle_mouse_press(_mouse_press(175, 175, Qt.KeyboardModifier.NoModifier))
    assert len(canvas.edges_map) == 2
    assert canvas.edges_map[edge.id].target == EdgeEndpoint.element(other.id)


def test_common_command_ids_exist_for_both_frame_kinds(scene):
    canvas, view, frame, feature, history = scene
    expected = {
        "frameAction_geometry",
        "frameAction_duplicate",
        "frameAction_copy",
        "frameAction_isolate",
        "frameAction_next_attention",
    }
    for subject in (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    ):
        menu = QMenu(view)
        add_frame_actions(menu, canvas, subject)
        ids = {a.objectName() for a in menu.findChildren(QAction)}
        assert expected <= ids


def test_keyboard_moves_only_the_focused_canvas(scene, qtbot):
    canvas, view, frame, feature, history = scene
    view.show()
    view.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    qtbot.keyClick(view, Qt.Key.Key_Right)
    assert frame.x1 == 11
    edit = QLineEdit(view)
    edit.show()
    edit.setFocus()
    qtbot.keyClick(edit, Qt.Key.Key_Right)
    assert frame.x1 == 11


def test_resize_constraints_keep_aspect_ratio():
    from PySide6.QtCore import QRectF

    rect = resized_rect(
        QRectF(0, 0, 40, 20),
        ResizeHandleType.BOTTOM_RIGHT,
        QPointF(70, 24),
        proportions=True,
    )
    assert rect.width() == 70 and rect.height() == 35
