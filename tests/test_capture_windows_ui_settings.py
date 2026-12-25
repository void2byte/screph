from __future__ import annotations
from ui_common.combobox import combo_item_enabled
from screph_capture.window_target import WindowHint

import pytest
from screph_capture import win32_targets
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from screen_selector.capture.domain.capture_settings import (
    AutomationContextSettings,
    CaptureSettings,
)
from screph_process import platform_support
from screen_selector.capture.settings import capture_strategy_settings
from screen_selector.capture.settings.capture_settings_editor import (
    CaptureSettingsEditorWidget,
)
from screen_selector.capture.settings.capture_strategy_settings import (
    AutomationContextSettingsWidget,
)
from screen_selector.capture.settings_schema import (
    CAPTURE_USER_DEFAULTS,
    get_capture_provider,
)


class _MemorySettingsManager:
    def __init__(self) -> None:
        self.values: dict[str, object] = {"selector.app_mode": "general"}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_capture_windows_ui_setting_defaults_and_round_trips_through_manager():
    key = "capture.automation_context.capture_windows_ui"
    manager = _MemorySettingsManager()

    assert (
        CAPTURE_USER_DEFAULTS["capture"]["automation_context"]["capture_windows_ui"]
        is False
    )
    assert any(spec.key == key for spec in get_capture_provider().specs)

    settings = CaptureSettings(settings_manager=manager)
    assert settings.automation_context_settings.capture_windows_ui is False

    settings.update_automation_context_settings(capture_windows_ui=True)

    assert settings.get_settings_dict()["automation_context_settings"]["capture_windows_ui"] is True
    assert manager.values[key] is True
    assert CaptureSettings(settings_manager=manager).automation_context_settings.capture_windows_ui is True


def test_windows_ui_checkbox_emits_setting_and_editor_applies_it(qapp):
    widget = AutomationContextSettingsWidget(settings_manager=_MemorySettingsManager())
    widget.set_settings(AutomationContextSettings(capture_windows_ui=True))

    checkbox = widget.capture_windows_ui_checkbox
    assert checkbox.objectName() == "captureWindowsUiCheckbox"
    assert checkbox.isChecked() is True
    assert checkbox.text() == "Записывать контекст Windows UI"
    assert "ограниченный путь предков" in checkbox.toolTip()
    assert "следующей записи" in checkbox.toolTip()

    emitted: list[dict] = []
    widget.settings_changed.connect(emitted.append)
    checkbox.click()
    assert emitted[-1]["capture_windows_ui"] is False

    QApplication.sendEvent(widget, QEvent(QEvent.Type.LanguageChange))
    assert checkbox.text() == "Записывать контекст Windows UI"

    manager = _MemorySettingsManager()
    settings = CaptureSettings(settings_manager=manager)
    editor = CaptureSettingsEditorWidget(capture_settings=settings)
    editor_checkbox = editor.automation_context_settings.capture_windows_ui_checkbox
    editor_checkbox.setChecked(True)
    editor.apply_settings()

    assert settings.automation_context_settings.capture_windows_ui is True
    assert manager.values["capture.automation_context.capture_windows_ui"] is True


def test_advanced_desktop_capture_settings_are_disabled_but_preserved_headless(
    qapp, monkeypatch
):
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.setattr(
        win32_targets,
        "enumerate_top_level_windows",
        lambda **kwargs: pytest.fail("window enumeration must not run"),
    )
    monkeypatch.setattr(
        capture_strategy_settings,
        "enumerate_monitors",
        lambda: pytest.fail("monitor enumeration must not run"),
    )

    settings = CaptureSettings(settings_manager=_MemorySettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_capture_scope_settings(
        mode="selected_window",
        window_hint=WindowHint("win32", "Saved window", "SavedClass"),
        monitor_device_name="DISPLAY2",
    )
    saved_scope = settings.capture_scope_settings

    editor = CaptureSettingsEditorWidget(capture_settings=settings)

    assert not editor.strategy_settings.isEnabled()
    assert not editor.capture_scope_settings.isEnabled()
    assert not editor.action_sequence_settings.isEnabled()
    assert "X11 DISPLAY" in editor.strategy_settings.toolTip()
    assert editor.strategy_settings.get_strategy() == "action_sequence"
    assert editor.capture_scope_settings.get_settings() == saved_scope

    editor.capture_scope_settings.refresh_windows_button.click()
    editor.capture_scope_settings.refresh_monitors_button.click()
    editor.apply_settings()

    assert settings.recording_strategy == "action_sequence"
    assert settings.capture_scope_settings == saved_scope


def test_x11_settings_enable_screen_but_preserve_disabled_action_options(qapp, qtbot, monkeypatch):
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    monkeypatch.setenv("DISPLAY", ":7")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(win32_targets, "enumerate_top_level_windows",
        lambda **_kwargs: pytest.fail("window enumeration must not run"))
    settings = CaptureSettings(settings_manager=_MemorySettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_user_action_logging_settings(enabled=True, full_document=True)
    settings.update_automation_context_settings(enabled=True, capture_windows_ui=True)
    settings.update_capture_scope_settings(mode="selected_window", window_hint=WindowHint("win32", "Saved window", "SavedClass"))
    saved_scope = settings.capture_scope_settings
    editor = CaptureSettingsEditorWidget(capture_settings=settings)
    qtbot.addWidget(editor)
    QApplication.sendEvent(editor, QEvent(QEvent.Type.LanguageChange))
    assert editor.strategy_settings.isEnabled() and editor.capture_scope_settings.isEnabled()
    for widget in (editor.action_sequence_settings, editor.automation_context_settings,
                   editor.user_action_settings, editor.input_diagnostics_settings):
        assert not widget.isEnabled()
        assert "только в Windows" in widget.toolTip()
    for mode in ("active_monitor", "selected_window", "follow_active_window"):
        index = editor.capture_scope_combo.findData(mode)
        assert combo_item_enabled(editor.capture_scope_combo, index) is platform_support.supports_window_capture()
    assert editor.capture_scope_settings.window_options_row.isEnabled() is platform_support.supports_window_capture()
    assert editor.auto_start_stream_chk.isEnabled()
    editor.apply_settings()
    assert settings.recording_strategy == "action_sequence"
    assert settings.capture_scope_settings == saved_scope
    assert settings.user_action_logging_settings.enabled
    assert settings.automation_context_settings.capture_windows_ui
