"""Portable source boundaries must reject native actions before side effects."""

from ui_common.combobox import combo_item_enabled
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screph_process import platform_support
from utils import app_paths, update_service


@pytest.mark.parametrize("platform_id, expected", [
    ("win32", "windows"), ("linux", "linux"), ("darwin", "macos"),
    ("freebsd14", "unsupported"),
])
def test_host_platform_policy(monkeypatch, platform_id, expected):
    monkeypatch.setattr(platform_support.sys, "platform", platform_id)
    assert platform_support.current_platform() == expected
    assert platform_support.supports_action_recording() == (expected == "windows")


@pytest.mark.parametrize("host", ["linux", "macos"])
def test_data_is_outside_installation_and_override_wins(monkeypatch, tmp_path, host):
    monkeypatch.setattr(app_paths, "current_platform", lambda: host)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    expected = (tmp_path / ".local/share/screph" if host == "linux"
                else tmp_path / "Library/Application Support/Screph")
    assert app_paths.get_runtime_data_dir() == expected
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "isolated"))
    assert app_paths.get_runtime_data_dir() == (tmp_path / "isolated").resolve()


def test_linux_xdg_data_home_requires_absolute_path(monkeypatch, tmp_path):
    monkeypatch.setattr(app_paths, "current_platform", lambda: "linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", "relative/data")
    assert app_paths.get_runtime_data_dir() == tmp_path / ".local/share/screph"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert app_paths.get_runtime_data_dir() == tmp_path / "data/screph"


def test_portable_hotkeys_do_not_touch_hook_backend(monkeypatch, qapp):
    from screen_selector.tray import hotkeys
    backend = Mock()
    monkeypatch.setattr(hotkeys, "keyboard", backend)
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    manager = hotkeys.KeyboardHotkeyManager(platform="linux")
    try:
        assert not manager.available
        assert not manager.register_hotkey("F2", lambda: None)
        manager.stop()
        assert not backend.mock_calls
        assert manager.callbacks == {}
    finally:
        manager.deleteLater()


def test_portable_screenshot_rejected_before_minimize_or_timer(monkeypatch, qapp, tmp_path):
    from screen_selector.selector.application.screenshot_service import ScreenshotService
    monkeypatch.setattr(platform_support, "current_platform", lambda: "macos")
    window = Mock()
    service = ScreenshotService(window, str(tmp_path))
    failures, statuses = [], []
    service.screenshot_failed.connect(failures.append)
    service.status_update.connect(statuses.append)
    try:
        assert not service.request_screenshot()
        assert len(failures) == 1
        assert len(statuses) == 1
        assert not service._timer.isActive()
        window.showMinimized.assert_not_called()
        window.hide.assert_not_called()
    finally:
        service.deleteLater()


def test_portable_input_settings_is_explicit_unavailable_page(monkeypatch, qtbot):
    from gui.main_window import MainWindow, UnavailableInputSettings
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    page = MainWindow._create_input_emulation_tab(None)
    qtbot.addWidget(page)
    assert isinstance(page, UnavailableInputSettings)
    assert page.text()
    page.retranslate_ui()


def test_portable_updater_never_fetches_windows_repository(monkeypatch):
    monkeypatch.setattr(update_service, "current_platform", lambda: "macos")
    monkeypatch.setattr(update_service, "get_update_manager_state", lambda:
        update_service.UpdateManagerState("1.0", "stable", "https://example.test/windows", None))
    fetch = Mock(side_effect=AssertionError("must not fetch Windows updates"))
    monkeypatch.setattr(update_service, "fetch_url_bytes", fetch)
    assert update_service.find_maintenance_tool() is None
    assert update_service.should_run_startup_update_check(None) == (False, "unsupported_platform")
    result = update_service.check_for_updates()
    assert not result.checked_successfully
    assert not result.is_update_available
    assert result.update_repository_url == ""
    fetch.assert_not_called()


@pytest.mark.parametrize("selected", ["skip", "local"])
def test_dependency_source_ui_preserves_unavailable_choice(qtbot, selected):
    from PySide6.QtWidgets import QComboBox
    from gui.runtime_dependencies_tab import RuntimeDependenciesTab
    from runtime.dependencies.state_store import RuntimeDependencyComponentState
    state = RuntimeDependencyComponentState(
        id="cv.runtime", title="CV", group="cv", feature_gate="cv_analysis",
        selected_source=selected, effective_source=selected, status="unknown",
        local_status="unavailable", global_status="unknown",
        available_sources=("global", "custom", "skip"), platform="linux",
    )
    combo = QComboBox()
    qtbot.addWidget(combo)
    RuntimeDependenciesTab._fill_source_combo(SimpleNamespace(tr=lambda text: text), combo,
                                             state, advanced=True)
    assert combo.currentData() == selected
    assert combo.findData("install_global") == -1
    assert combo.findData("custom") >= 0
    local = combo.findData("local")
    if selected == "local":
        assert local >= 0
        assert not combo_item_enabled(combo, local)
    else:
        assert local == -1
