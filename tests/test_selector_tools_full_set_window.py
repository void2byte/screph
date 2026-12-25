"""The full Canvas tool set in the real Selector window."""

import json
import os
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QColor, QImage, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu

from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.creation_tools import CreationIntent
from screen_selector.selector.domain.features import FeatureKind
from screen_selector.selector.domain.models import EdgeType, ScreenElement
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject

EDIT_TOOLS = ("universal", "select", "move", "resize", "relation", "navigate")


def _frames(window, qtbot):
    canvas, capture = window.canvas_controller, window.screen_capture_widget
    shot = QImage(640, 360, QImage.Format.Format_RGB32)
    shot.fill(QColor(230, 230, 230))
    assert capture.add_captured_frame(QPixmap.fromImage(shot))
    qtbot.waitUntil(lambda: canvas.image_source is not None
                    and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
    token = canvas.geometry_source_revision_token()
    created = {}
    for name, bounds in {"large": (80, 60, 360, 260), "small": (160, 120, 240, 180)}.items():
        element = ScreenElement(*bounds, name=name, properties={
            **source_properties(canvas), "geometry_source_revision": token})
        canvas.create_element(element)
        created[name] = canvas.elements_cache[element.id]
    return created


def _drag(view, start, end):
    """Real mouse events on the Canvas widget, in image coordinates."""
    points = [view.map_canvas_to_widget(QPointF(*point)).toPoint() for point in (start, end)]
    QTest.mouseMove(view, points[0])
    QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, points[0])
    middle = (points[0] + points[1]) / 2
    for point in (middle, points[1]):
        QTest.mouseMove(view, point)
        # QTest.mouseMove sends no buttons on some platforms; the Canvas reads them.
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        QApplication.sendEvent(view, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(point), QPointF(view.mapToGlobal(point)),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, points[1])


def test_window_opens_with_universal_and_every_tool_beside_it(qtbot, monkeypatch, tmp_path):
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1600, 1000)
        window.show()
        panel, canvas = window.tools_panel, window.canvas_controller
        assert canvas.mode.value == "universal"
        assert panel.current_tool_preset().mode == "universal"
        assert not panel.tool_preferences.expanded
        assert panel.edit_tool_order == EDIT_TOOLS
        for mode in EDIT_TOOLS:
            button = panel.mode_buttons[mode]
            assert button.isVisible(), mode
            assert button.isEnabled(), mode

        # One interaction menu for View and the gear; no platform sets in it.
        menu = window._selector_interaction_menu
        assert panel.interaction_settings_button.menu() is menu
        assert menu.menuAction() in window._selector_view_menu.actions()
        names = [action.objectName() for action in menu.findChildren(QAction)]
        assert "canvasClickCreateEnabled" in names and "canvasCursorHintsEnabled" in names
        assert not [name for name in names if name.startswith("canvasInteractionProfile_")]
        assert window.findChild(QMenu, "canvasInteractionProfileMenu") is None

        # Every button activates its tool on the real Canvas controller.
        for mode in ("select", "move", "resize", "relation", "navigate", "universal"):
            QTest.mouseClick(panel.mode_buttons[mode], Qt.MouseButton.LeftButton)
            assert canvas.mode.value == mode
            assert panel.mode_buttons[mode].isChecked()

        # The option reaches the Canvas owner and leaves the tool alone.
        option = menu.findChild(QAction, "canvasClickCreateEnabled")
        option.trigger()
        assert canvas.click_create and panel.click_create
        assert canvas.mode.value == "universal"
        option.trigger()
        assert not canvas.click_create

        palette = panel.create_canvas_tool_palette(parent=window.canvas_view)
        assert tuple(palette.buttons)[:len(EDIT_TOOLS)] == EDIT_TOOLS
        assert all(not button.isHidden() for button in palette.buttons.values())
        palette.deleteLater()

        folder = os.environ.get("SCREPH_TOOLS_SNAPSHOT_DIR")
        if folder:
            window.grab().save(str(Path(folder) / "selector-tools-full-set.png"))
    finally:
        window.close()


def test_move_and_resize_tools_act_on_the_selected_frame_among_overlapping_ones(
        qtbot, monkeypatch, tmp_path):
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1600, 1000)
        window.show()
        panel, canvas, view = window.tools_panel, window.canvas_controller, window.canvas_view
        frames = _frames(window, qtbot)
        large, small = frames["large"], frames["small"]
        qtbot.waitUntil(lambda: view.width() > 100 and view.isVisible(), timeout=5000)

        # Universal takes the smallest frame under the pointer.
        canvas.set_selection_subject(SelectionSubject.element(large.id))
        _drag(view, (200, 150), (220, 170))
        assert (small.x1, small.y1) == (180, 140)
        assert (large.x1, large.y1) == (80, 60)
        window.undo_router.undo_action.trigger()
        qtbot.waitUntil(lambda: (small.x1, small.y1) == (160, 120), timeout=5000)

        # Move takes the selected frame at the same point.
        canvas.set_selection_subject(SelectionSubject.element(large.id))
        QTest.mouseClick(panel.mode_buttons["move"], Qt.MouseButton.LeftButton)
        assert canvas.mode.value == "move"
        _drag(view, (200, 150), (220, 170))
        assert (large.x1, large.y1) == (100, 80)
        assert (small.x1, small.y1) == (160, 120)
        assert canvas.selection_subject == SelectionSubject.element(large.id)

        # Resize edits the selected frame by its border.
        QTest.mouseClick(panel.mode_buttons["resize"], Qt.MouseButton.LeftButton)
        assert canvas.mode.value == "resize"
        _drag(view, (100, 170), (90, 170))
        assert (large.x1, large.y1, large.x2) == (90, 80, 380)
        assert (small.x1, small.y1) == (160, 120)

        folder = os.environ.get("SCREPH_TOOLS_SNAPSHOT_DIR")
        if folder:
            window.grab().save(str(Path(folder) / "selector-tools-overlap.png"))
    finally:
        window.close()


def test_pixel_feature_inside_selection_area_survives_project_reload(qtbot, monkeypatch, tmp_path):
    from application_test_lab.canvas.creation import choose_combo
    from tests.test_image_edit_agent import _window

    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(1600, 1000)
        window.show()
        panel, canvas, view = window.tools_panel, window.canvas_controller, window.canvas_view
        capture = window.screen_capture_widget
        image = QImage(640, 360, QImage.Format.Format_RGB32)
        image.fill(QColor(230, 230, 230))
        image.setPixelColor(200, 150, QColor(22, 111, 44))
        assert capture.add_captured_frame(QPixmap.fromImage(image))
        qtbot.waitUntil(lambda: canvas.image_source is not None and bool(canvas.image_source.frame_ref), timeout=10000)
        view.set_scale_factor(1.0)

        combo = panel.creation_intent_combo
        assert canvas.mode.value == "universal"
        choose_combo(combo, CreationIntent.SELECTION_AREA.value)
        _drag(view, (100, 80), (300, 220))
        (area,) = canvas.elements_cache.values()
        assert is_selection_area(area)

        choose_combo(combo, CreationIntent.FEATURE_PIXEL.value)
        assert canvas.mode.value == "pick_pixel"
        history = window.project_undo_service
        before = history.stack.index()
        point = view.map_canvas_to_widget(QPointF(200, 150)).toPoint()
        qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
        (feature,) = canvas.features_cache.values()
        assert feature.kind is FeatureKind.PIXEL
        assert feature.point.as_tuple() == (200, 150)
        assert feature.color["rgb"] == [22, 111, 44]
        assert feature.properties["geometry_source_frame_ref"] == canvas.image_source.frame_ref
        assert canvas.selection_subject == SelectionSubject.feature(feature.id)
        assert feature.owner_element_id == ""
        assert set(canvas.elements_cache) == {area.id}
        assert history.stack.index() == before + 1

        assert history.undo().ok and feature.id not in canvas.features_cache
        assert history.redo().ok and feature.id in canvas.features_cache
        edge = canvas.create_subject_relation(
            SelectionSubject.element(area.id), SelectionSubject.feature(feature.id),
            edge_type=EdgeType.ASSOCIATION,
        )
        assert edge is not None

        path = tmp_path / "saved" / "project.json"
        path.parent.mkdir()
        assert canvas.data_manager.save_annotations(str(path)), canvas.data_manager.current_save_diagnostics
        payload = json.loads(path.read_text(encoding="utf-8"))
        (saved,) = payload["image_features"]
        assert saved["id"] == feature.id and saved["kind"] == "pixel"
        assert saved["point"]["x"] == 200 and saved["point"]["y"] == 150
        assert saved["color"] == feature.color

        assert canvas.load_project(str(path))
        qtbot.waitUntil(lambda: not capture.is_media_import_pending(), timeout=10000)
        restored = canvas.features_cache[feature.id]
        assert restored.point == feature.point and restored.color == feature.color
        assert canvas.edges_map[edge.id].target == edge.target
        assert canvas.is_feature_visible(feature.id)
    finally:
        window._closing_for_update = True
        window.close()
