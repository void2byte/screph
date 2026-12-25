"""Cross-kind geometry, copy ownership and stale-command regressions."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QAction, QImage, QMouseEvent
from PySide6.QtWidgets import QMainWindow, QMenu

from screen_selector.selector.domain.geometry import GeometryKind
from screen_selector.selector.domain.features import FeatureGeometry
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.authoring.frames.attention import (isolate)
from screen_selector.selector.ui.authoring.frames.clipboard import (capture_frames, paste_frames)
from screen_selector.selector.ui.authoring.frames.contour import (edit_vertex)
from screen_selector.selector.ui.authoring.frames.geometry import (apply_plan)
from screen_selector.selector.ui.authoring.frames.geometry_dialog import (FrameGeometryDialog)
from screen_selector.selector.ui.authoring.frames.menu import (add_frame_actions)
from screen_selector.selector.ui.authoring.frames.visibility import (set_visible)
from screen_selector.selector.ui.shell.main_window_events import handle_key_press
from screen_selector.selector.ui.tools.panel import ToolsPanel
from test_canvas_select_drag import scene
from test_canvas_frame_picking import _mark_dataset
from test_selector_canvas_selection_area_multi_selection import (
    _add_element,
    _mouse_press,
    _mouse_release,
    _mouse_drag_move,
)


def polygon(canvas, frame, feature, kind):
    subject = (
        SelectionSubject.feature(feature.id)
        if kind == "feature"
        else SelectionSubject.element(frame.id)
    )
    original = feature.geometry.geometry_v1 if kind == "feature" else frame.geometry_v1
    geometry = replace(
        original,
        kind=GeometryKind.POLYGON,
        points=((10, 10), (40, 10), (40, 40), (10, 40)),
    )
    if kind == "feature":
        feature.geometry = FeatureGeometry.from_geometry_v1(geometry)
    else:
        frame.geometry_v1 = geometry
        if kind == "dataset":
            _mark_dataset(frame)
    canvas.set_selection_subject(subject)
    return subject


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_vertex_commands_and_locks_are_shared(scene, kind):
    canvas, view, frame, feature, history = scene
    subject = polygon(canvas, frame, feature, kind)
    assert edit_vertex(canvas, subject, "move", dx=3, dy=2)
    assert history.stack.count() == 1
    assert edit_vertex(canvas, subject, "insert", point=QPointF(40, 25))
    assert history.stack.count() == 2
    assert edit_vertex(canvas, subject, "delete")
    assert history.stack.count() == 3
    canvas.set_object_locked(subject.kind, subject.id, True)
    before = history.stack.count()
    for operation in ("move", "insert", "delete"):
        assert not edit_vertex(canvas, subject, operation, dx=5, point=QPointF(25, 40))
    assert history.stack.count() == before


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_resize_double_click_edits_the_selected_contour(scene, kind):
    canvas, view, frame, feature, history = scene
    subject = polygon(canvas, frame, feature, kind)
    canvas.set_mode("resize")
    canvas.handle_mouse_double_click(
        _mouse_press(40, 25, Qt.KeyboardModifier.NoModifier)
    )
    assert history.stack.count() == 1
    canvas.handle_mouse_double_click(
        _mouse_press(40, 25, Qt.KeyboardModifier.NoModifier)
    )
    assert history.stack.count() == 2
    assert canvas.selection_subject == subject


def test_feature_contour_receives_tab_and_grid_keys_in_canvas(scene, qtbot):
    canvas, view, frame, feature, history = scene
    polygon(canvas, frame, feature, "feature")
    canvas.set_mode("resize")
    view.show()
    view.activateWindow()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    canvas.update_view()
    qtbot.keyClick(view, Qt.Key.Key_Tab)
    assert canvas.feature_controller.active_vertex_index == 1
    qtbot.keyClick(view, Qt.Key.Key_G)
    assert canvas.frame_action_state.snap_to_grid
    qtbot.keyClick(view, Qt.Key.Key_Plus)
    assert canvas.frame_action_state.grid_size == 11
    assert view.hasFocus()


def test_delete_key_prioritizes_contour_then_selected_object(scene, qtbot):
    canvas, view, frame, feature, history = scene
    deleted = []

    class Window(QMainWindow):
        def keyPressEvent(self, event):
            if not handle_key_press(self, event):
                super().keyPressEvent(event)

    window = Window()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.action_handler = SimpleNamespace(
        handle_delete_selected_element=lambda: deleted.append("selected")
    )
    window.is_true_fullscreen = False
    window.setCentralWidget(view)
    panel = ToolsPanel(window)
    assert not hasattr(panel, "delete_shortcut")
    polygon(canvas, frame, feature, "feature")
    canvas.set_mode("resize")
    window.show()
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    canvas.update_view()
    qtbot.keyClick(view, Qt.Key.Key_Tab)
    before = history.stack.count()
    qtbot.keyClick(view, Qt.Key.Key_Delete)
    assert history.stack.count() == before + 1
    assert deleted == []
    canvas.set_mode("create_polygon")
    for point in (QPointF(150, 150), QPointF(220, 150)):
        qtbot.mouseClick(
            view,
            Qt.MouseButton.LeftButton,
            pos=view.map_canvas_to_widget(point).toPoint(),
        )
    draft = canvas.element_controller.region_draft
    assert draft is not None and len(draft.points) == 2
    qtbot.keyClick(view, Qt.Key.Key_Delete)
    assert len(canvas.element_controller.region_draft.points) == 1
    assert deleted == []
    canvas.cancel_region_draft()
    canvas.set_mode("select")
    qtbot.keyClick(view, Qt.Key.Key_Delete)
    assert deleted == ["selected"]


@pytest.mark.parametrize("feature_frame", [False, True])
def test_move_mode_uses_axis_constraint_and_one_undo(scene, feature_frame):
    canvas, view, frame, feature, history = scene
    canvas.set_mode("move")
    x = 70 if feature_frame else 25
    canvas.handle_mouse_press(_mouse_press(x, x, Qt.KeyboardModifier.NoModifier))
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(x + 20, x + 7),
        QPointF(x + 20, x + 7),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ShiftModifier,
    )
    canvas.handle_mouse_move(event)
    canvas.handle_mouse_release(_mouse_release(x + 20, x + 7))
    assert (
        (feature.geometry.x, feature.geometry.y) == (80, 60)
        if feature_frame
        else (frame.x1, frame.y1) == (30, 10)
    )
    assert history.stack.count() == 1


def test_invalid_preview_restores_every_participant(scene):
    canvas, view, frame, feature, history = scene
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )

    def broken(items):
        plans = {key: geometry.translated(30, 0) for key, geometry in items.items()}
        plans[("feature", "missing")] = next(iter(plans.values()))
        return plans

    with pytest.raises(KeyError):
        apply_plan(canvas, subjects, broken, label="test invalid plan")
    assert frame.x1 == 10 and feature.geometry.x == 60
    assert history.stack.count() == 0


def set_source(canvas, width, height, digest):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    canvas.set_image_source(
        CanvasImageSource(
            image=image,
            context=CanvasImageContext(
                source_image_sha256=digest, raw_size_px={"w": width, "h": height}
            ),
        )
    )


def test_cross_image_copy_maps_geometry_and_internal_edges_once(scene):
    canvas, view, frame, feature, history = scene
    set_source(canvas, 100, 100, "a" * 64)
    frame.properties["geometry_source_revision"] = (
        canvas.geometry_source_revision_token()
    )
    feature.geometry.source_revision = canvas.geometry_source_revision_token()
    feature.properties["geometry_source_revision"] = (
        canvas.geometry_source_revision_token()
    )
    canvas._relation_service().create_edge(
        EdgeEndpoint.element(frame.id),
        EdgeEndpoint.feature(feature.id),
        edge_type=EdgeType.ASSOCIATION,
    )
    clipboard = capture_frames(
        canvas,
        (SelectionSubject.element(frame.id), SelectionSubject.feature(feature.id)),
    )
    set_source(canvas, 200, 300, "b" * 64)
    before = history.stack.count()
    copies = paste_frames(canvas, clipboard, mapping="relative", include_relations=True)
    assert len(copies) == 2
    copied_frame = canvas.elements_cache[copies[0].id]
    assert (copied_frame.x1, copied_frame.y1, copied_frame.x2, copied_frame.y2) == (
        20,
        30,
        80,
        120,
    )
    assert (
        copied_frame.geometry_v1.source_revision
        == canvas.geometry_source_revision_token()
    )
    assert len(canvas.edges_map) == 2
    assert set(canvas.selection_set) == set(copies)
    assert history.stack.count() == before + 1
    assert history.undo().ok
    assert len(canvas.edges_map) == 1


def test_numeric_preview_rejects_source_switch_without_mutation(scene, qtbot):
    canvas, view, frame, feature, history = scene
    dialog = FrameGeometryDialog(canvas, (SelectionSubject.element(frame.id),))
    qtbot.addWidget(dialog)
    dialog.fields["x"].setValue(25)
    set_source(canvas, 100, 100, "c" * 64)
    dialog.accept()
    assert frame.x1 == 10
    assert history.stack.count() == 0


def test_isolation_related_is_one_hop_and_hide_excludes_children(scene):
    canvas, view, frame, feature, history = scene
    child = _add_element(canvas, "child", (15, 15, 20, 20))
    outer = _add_element(canvas, "outer", (100, 100, 120, 120))
    service = canvas._relation_service()
    service.create_edge(
        EdgeEndpoint.element(frame.id),
        EdgeEndpoint.element(child.id),
        edge_type=EdgeType.HIERARCHY,
    )
    service.create_edge(
        EdgeEndpoint.element(child.id),
        EdgeEndpoint.element(outer.id),
        edge_type=EdgeType.ASSOCIATION,
    )
    isolate(canvas, (SelectionSubject.element(frame.id),), related=True)
    assert child.id in canvas.visible_elements_map()
    assert outer.id not in canvas.visible_elements_map()
    isolate(canvas, ())
    assert set_visible(canvas, (SelectionSubject.element(frame.id),), False)
    assert child.id not in canvas.hidden_element_ids


def test_common_menu_exposes_learning_batch_for_real_owner_port(scene):
    canvas, view, frame, feature, history = scene
    frame.properties["learning_dataset_receipt"] = {"exists": True}
    canvas.main_window_logic.learning_workspace = SimpleNamespace(
        canvas_dataset_receipts=SimpleNamespace(last_frame_batch=None)
    )
    menu = QMenu(view)
    add_frame_actions(menu, canvas, SelectionSubject.element(frame.id))
    assert menu.findChild(QAction, "frameAction_dataset_class") is not None
