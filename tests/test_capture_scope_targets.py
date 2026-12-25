from dataclasses import replace

import pytest

from screph_capture.contracts import PhysicalRect
from screph_capture.window_contracts import WindowInfo
from screph_capture.win32_targets import MonitorInfo
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings
from screen_selector.capture.settings import capture_strategy_settings as module
from screen_selector.capture.settings.capture_strategy_settings import CaptureScopeSettingsWidget
from window_capture_test_support import session_factory


def test_settings_picker_requires_explicit_live_selection(qtbot, session_factory):
    session, native = session_factory()
    widget = CaptureScopeSettingsWidget(window_session=session)
    qtbot.addWidget(widget)
    widget.set_settings(CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint))
    changes = []
    widget.settings_changed.connect(changes.append)
    widget.refresh_windows()
    qtbot.waitUntil(lambda: not widget.window_catalogue.loading)
    assert session.snapshot()["selected_reference"] is None
    assert widget.get_settings().window_hint == native.window.hint
    assert changes == []
    widget.window_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: bool(changes))
    assert session.snapshot()["selected_reference"] == native.window.reference
    assert changes[0]["window_hint"] == native.window.hint.to_dict()
    assert widget.window_target_row.isHidden() is False
    assert widget.monitor_target_row.isHidden() is True


def test_settings_picker_and_compact_picker_share_only_one_authority(qtbot, session_factory):
    from screen_selector.capture.ui.scope_picker import CaptureScopePicker
    session, native = session_factory()
    compact = CaptureScopePicker(window_session=session)
    full = CaptureScopeSettingsWidget(window_session=session)
    qtbot.addWidget(compact)
    qtbot.addWidget(full)
    settings = CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint)
    compact.set_settings(settings)
    full.set_settings(settings)
    full.refresh_windows()
    qtbot.waitUntil(lambda: not full.window_catalogue.loading)
    full.window_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: isinstance(compact.target_combo.currentData(), WindowInfo))
    assert compact.window_catalogue.session is full.window_catalogue.session is session
    assert compact.target_combo.currentData().reference == native.window.reference
    full.window_combo.setCurrentIndex(0)
    qtbot.waitUntil(lambda: compact.window_catalogue.selected_window is None)
    assert session.snapshot()["selected_reference"] is None


def test_settings_picker_selects_monitor_and_retains_missing_identity(qtbot, monkeypatch):
    monitor = MonitorInfo(10, "DISPLAY2", PhysicalRect(-1920, 88, 1920, 1080), False)
    monkeypatch.setattr(module, "enumerate_monitors", lambda: [monitor])
    widget = CaptureScopeSettingsWidget()
    qtbot.addWidget(widget)
    widget.scope_combo.setCurrentIndex(widget.scope_combo.findData("selected_monitor"))
    widget.refresh_monitors()
    widget.monitor_combo.setCurrentIndex(1)
    assert widget.get_settings().monitor_device_name == monitor.device_name
    monkeypatch.setattr(module, "enumerate_monitors", lambda: [])
    widget.refresh_monitors()
    assert widget.get_settings().monitor_device_name == monitor.device_name
    assert "недоступен" in widget.monitor_combo.currentText()
