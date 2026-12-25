from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtWidgets import QMainWindow, QWidget

from screen_selector.selector import app as selector_app
from screen_selector.selector.application import screenshot_service
from screen_selector.selector.persistence import data_manager


def test_launcher_shows_editor_before_reporting_unavailable_autosave(qapp, qtbot, monkeypatch, tmp_path):
    import gui.theme

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("blocked", encoding="utf-8")
    autosave_dir = str(blocker / "autosave")
    window = QMainWindow()
    qtbot.addWidget(window)
    window.canvas_controller = SimpleNamespace(
        data_manager=SimpleNamespace(load_auto_save=Mock(side_effect=PermissionError("Access denied"))),
    )
    window.frame_service = SimpleNamespace(complete_startup=Mock())
    factory = Mock(return_value=window)
    notices = []
    monkeypatch.setattr(selector_app, "_main_window_instance", None)
    monkeypatch.setattr(selector_app, "MainWindow", factory)
    monkeypatch.setattr(selector_app, "selector_autosave_path", lambda _: autosave_dir)
    monkeypatch.setattr(selector_app, "install_global_spinbox_scrubbing", lambda _: None)
    monkeypatch.setattr(selector_app, "finalize_window_state_after_show", lambda _: None)
    monkeypatch.setattr(gui.theme, "apply_global_theme", lambda *_, **__: None)
    monkeypatch.setattr(selector_app, "show_non_blocking_message_box", lambda *_, **kw: notices.append(kw))

    assert selector_app.launch_main_window(
        settings_manager=object(), q_application_instance=qapp, voice_session_runtime=object(),
    ) is window
    assert window.isVisible()
    assert factory.call_args.kwargs["auto_save_base_dir"] == autosave_dir
    qtbot.waitUntil(lambda: bool(notices))
    assert "Access denied" in notices[0]["text"]
    window.frame_service.complete_startup.assert_called_once_with(restore_ok=False)


def test_autosave_permission_error_is_not_an_absent_project(monkeypatch, tmp_path):
    path = str(tmp_path / "autosave_session.json")
    manager = SimpleNamespace(get_auto_save_filepath=lambda: path)
    stat = data_manager.os.stat

    def denied(target, *args, **kwargs):
        if str(target) == path:
            raise PermissionError("Access denied")
        return stat(target, *args, **kwargs)

    monkeypatch.setattr(data_manager.os, "stat", denied)
    with pytest.raises(PermissionError, match="Access denied"):
        data_manager.DataManager.load_auto_save(manager)


def test_missing_autosave_remains_an_empty_project(tmp_path):
    path = str(tmp_path / "missing" / "autosave_session.json")
    manager = SimpleNamespace(get_auto_save_filepath=lambda: path)
    assert data_manager.DataManager.load_auto_save(manager) == (False, path)


def test_screenshot_directory_is_created_only_on_write_and_can_recover(qtbot, tmp_path, monkeypatch):
    blocker = tmp_path / "session-root"
    blocker.write_text("blocked", encoding="utf-8")
    directory = blocker / "images"
    window = QWidget()
    qtbot.addWidget(window)
    notices = Mock()
    monkeypatch.setattr(screenshot_service.notifications, "critical", notices)
    service = screenshot_service.ScreenshotService(window, str(directory), parent=window)
    monkeypatch.setattr(service, "_png_compression", lambda _: 1)
    notices.assert_not_called()

    pixels = np.zeros((3, 4, 4), dtype=np.uint8)
    assert service.save_segment_rgba_view("segment", pixels) is None
    notices.assert_called_once()
    blocker.unlink()
    saved = service.save_segment_rgba_view("segment", pixels)
    assert saved is not None
    assert screenshot_service.QImage(saved).size().width() == 4
    assert directory.is_dir()
