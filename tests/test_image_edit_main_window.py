"""Real Selector window: edit the shown frame and publish it as a new frame."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPixmap

from gui.agent_composition import configure_builtin_agent_ui
from screen_selector.selector.domain.canvas_presentation import CanvasOverlayId
from screen_selector.selector.main_window import MainWindow
from settings_modules.settings_manager import SettingsManager
import ui_common.agent_ui_hooks as agent_ui_hooks


def test_real_window_edits_frame_into_new_lossless_frame(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    settings = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", settings)
    monkeypatch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks._hooks)
    configure_builtin_agent_ui()
    window = MainWindow(
        settings_manager=settings,
        auto_save_base_dir=str(tmp_path / "autosave"),
        default_save_dir=str(tmp_path / "projects"),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
        learning_workspace_root=tmp_path / "learning",
    )
    qtbot.addWidget(window)
    try:
        canvas = window.canvas_controller
        capture = window.screen_capture_widget
        block = window.tools_panel.image_edit_group
        assert window.tools_panel.image_edit_group.toggle.isChecked() is False

        shot = QImage(60, 40, QImage.Format.Format_RGB32)
        shot.fill(QColor(255, 255, 255))
        shot.setPixelColor(30, 20, QColor(10, 20, 30))
        if window.frame_service.startup_pending:
            window.frame_service.complete_startup(restore_ok=True)
        assert capture.add_captured_frame(QPixmap.fromImage(shot))
        qtbot.waitUntil(lambda: canvas.image_source is not None, timeout=10000)
        assert (canvas.image_source.width, canvas.image_source.height) == (60, 40)

        block.set_expanded(True)
        assert block._buttons["trim"].isEnabled()
        qtbot.mouseClick(block._buttons["trim"], Qt.MouseButton.LeftButton)
        controller = window.image_edit_controller
        assert controller.active and controller.session.size() == (1, 1)
        qtbot.mouseClick(block._buttons["pad"], Qt.MouseButton.LeftButton)
        block._rows[0].spin.setValue(2)
        block._pending_timer.timeout.emit()
        qtbot.mouseClick(block.confirm_button, Qt.MouseButton.LeftButton)
        assert controller.session.size() == (5, 5)
        hub_payload = window.canvas_view._view_aids.payload(
            CanvasOverlayId.IMAGE_EDIT_PREVIEW.value
        )
        assert hub_payload["image"].width() == 5
        # The original source is still the 60x40 screenshot.
        assert canvas.image_source.width == 60

        qtbot.mouseClick(block.commit_button, Qt.MouseButton.LeftButton)
        assert not controller.active
        assert capture.get_frame_count() == 2
        qtbot.waitUntil(
            lambda: canvas.image_source is not None and canvas.image_source.width == 5,
            timeout=10000,
        )
        published = canvas.image_source.image
        assert published.pixelColor(0, 0).alpha() == 0
        assert published.pixelColor(2, 2) == QColor(10, 20, 30, 255)
        metadata = capture.controller.model.frame_manager.get_frame_metadata(1)
        assert [step["kind"] for step in metadata["image_edit"]["operations"]] == ["crop", "pad"]
        assert metadata["image_edit"]["screen_translation"] == [28, 18]
        assert not window.canvas_view._view_aids.payload(CanvasOverlayId.IMAGE_EDIT_PREVIEW.value)
    finally:
        window._closing_for_update = True
        window.close()


def test_real_window_moves_markup_to_cropped_frame_and_undo_returns_it(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QWidget

    from screen_selector.selector.application.canvas.source_identity import source_properties
    from screen_selector.selector.domain.image_edit import Crop, EditRect
    from screen_selector.selector.domain.models import ScreenElement

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    settings = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", settings)
    monkeypatch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks._hooks)
    configure_builtin_agent_ui()
    window = MainWindow(
        settings_manager=settings,
        auto_save_base_dir=str(tmp_path / "autosave"),
        default_save_dir=str(tmp_path / "projects"),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
        learning_workspace_root=tmp_path / "learning",
    )
    qtbot.addWidget(window)
    try:
        canvas = window.canvas_controller
        capture = window.screen_capture_widget
        if window.frame_service.startup_pending:
            window.frame_service.complete_startup(restore_ok=True)
        shot = QImage(640, 360, QImage.Format.Format_RGB32)
        shot.fill(QColor(230, 230, 230))
        assert capture.add_captured_frame(QPixmap.fromImage(shot))
        qtbot.waitUntil(lambda: canvas.image_source is not None
                        and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
        original_ref = canvas.image_source.frame_ref
        token = canvas.geometry_source_revision_token()
        ids = {}
        for name, bounds in {"inside": (100, 80, 220, 160), "edge": (330, 140, 470, 230),
                             "outside": (520, 260, 600, 330)}.items():
            element = ScreenElement(*bounds, name=name, properties={
                **source_properties(canvas), "geometry_source_revision": token})
            canvas.create_element(element)
            ids[name] = element.id
        history_before = window.project_undo_service.stack.index()

        controller = window.image_edit_controller
        assert controller.apply(Crop(EditRect(60, 40, 340, 240)))
        assert controller.commit_to_timeline()
        qtbot.waitUntil(lambda: any(
            widget.objectName() == "imageEditMarkupDialog" and widget.isVisible()
            for widget in QApplication.topLevelWidgets()), timeout=5000)
        dialog = next(widget for widget in QApplication.topLevelWidgets()
                      if widget.objectName() == "imageEditMarkupDialog" and widget.isVisible())
        assert dialog.plan.counts(dialog.decision()) == {
            "inside": 1, "partial": 1, "outside": 1, "excluded": 0}
        assert capture.get_frame_count() == 1  # nothing is added before the decision
        dialog.findChild(QWidget, "imageEditMarkupOutside_delete").setChecked(True)
        qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: controller.last_transfer is not None, timeout=10000)
        assert capture.get_frame_count() == 2
        new_ref = canvas.image_source.frame_ref
        assert new_ref != original_ref
        inside = canvas.elements_cache[ids["inside"]]
        edge = canvas.elements_cache[ids["edge"]]
        assert (inside.x1, inside.y1, inside.x2, inside.y2) == (40, 40, 160, 120)
        assert (edge.x1, edge.y1, edge.x2, edge.y2) == (270, 100, 340, 190)
        assert inside.properties["geometry_source_frame_ref"] == new_ref
        assert ids["outside"] not in canvas.elements_cache
        qtbot.waitUntil(lambda: {ids["inside"], ids["edge"]} <= set(window.canvas_view.elements_to_draw),
                        timeout=5000)
        assert window.project_undo_service.stack.index() == history_before + 1

        window.project_undo_service.undo()
        restored = canvas.elements_cache[ids["inside"]]
        assert (restored.x1, restored.y1) == (100, 80)
        assert restored.properties["geometry_source_frame_ref"] == original_ref
        assert ids["outside"] in canvas.elements_cache
    finally:
        window._closing_for_update = True
        window.close()
