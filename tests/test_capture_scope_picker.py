from dataclasses import replace

import pytest

from screph_capture.contracts import PhysicalRect
from screph_capture.win32_targets import MonitorInfo
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings
from screen_selector.capture.ui import scope_picker as module
from window_capture_test_support import session_factory


MONITOR = MonitorInfo(10, r"\\.\DISPLAY2", PhysicalRect(-1920, 88, 1920, 1080), False)


@pytest.fixture
def picker(qtbot, monkeypatch, session_factory):
    session, native = session_factory()
    monkeypatch.setattr(module, "enumerate_monitors", lambda: [MONITOR])
    widget = module.CaptureScopePicker(window_session=session)
    qtbot.addWidget(widget)
    return widget, session, native


def test_reload_hint_never_binds_matching_live_window(picker, qtbot):
    widget, session, native = picker
    settings = CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint)
    changes = []
    widget.target_changed.connect(changes.append)
    widget.set_settings(settings)
    qtbot.waitUntil(lambda: not widget.window_catalogue.loading)
    assert widget.get_settings() == settings
    assert session.snapshot()["selected_reference"] is None
    assert changes == []
    assert "заново" in widget.status_label.text()
    widget.target_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: session.snapshot()["selected_reference"] is not None)
    qtbot.waitUntil(lambda: bool(changes))
    assert changes == [{"window_hint": native.window.hint.to_dict()}]
    assert widget.status_label.text() == ""


def test_same_title_new_claim_requires_explicit_selection(picker, qtbot):
    widget, session, native = picker
    widget.set_settings(CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint))
    qtbot.waitUntil(lambda: not widget.window_catalogue.loading)
    replacement = native.make_window(native_id=native.window.reference.native_id)
    native.windows = (replacement,)
    widget.refresh_targets()
    qtbot.waitUntil(lambda: not widget.window_catalogue.loading)
    assert session.snapshot()["selected_reference"] is None
    widget.target_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: session.snapshot()["selected_reference"] == replacement.reference)


def test_refresh_and_retranslation_preserve_exact_live_binding_quietly(picker, qtbot):
    widget, session, native = picker
    widget.set_settings(CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint))
    qtbot.waitUntil(lambda: not widget.window_catalogue.loading)
    widget.target_combo.setCurrentIndex(1)
    qtbot.waitUntil(lambda: widget.window_catalogue._select_ticket is None
                    and widget.window_catalogue.selected_window is not None)
    changes = []
    widget.target_changed.connect(changes.append)
    widget.refresh_targets()
    qtbot.waitUntil(lambda: not widget.window_catalogue.loading)
    widget.retranslate_ui()
    assert session.snapshot()["selected_reference"] == native.window.reference
    assert widget.get_settings().window_hint == native.window.hint
    assert changes == []


def test_missing_monitor_refresh_retains_saved_target_and_is_quiet(picker, monkeypatch):
    widget, _, _ = picker
    settings = CaptureScopeSettings(mode="selected_monitor", monitor_device_name=MONITOR.device_name)
    widget.set_settings(settings)
    changes = []
    widget.target_changed.connect(changes.append)
    monkeypatch.setattr(module, "enumerate_monitors", lambda: [])
    widget.refresh_targets()
    assert widget.get_settings() == settings and changes == []
    assert "недоступ" in widget.status_label.text()
    widget.target_combo.setCurrentIndex(0)
    assert changes == [{}]


def test_mode_and_cursor_edits_allow_synchronous_settings_feedback(picker):
    widget, _, native = picker
    settings = CaptureScopeSettings(window_hint=native.window.hint, window_capture_cursor=False)
    widget.set_settings(settings)
    modes, cursors = [], []
    widget.mode_changed.connect(modes.append)
    widget.cursor_changed.connect(cursors.append)
    widget.mode_changed.connect(lambda mode: widget.set_settings(replace(settings, mode=mode)))
    widget.cursor_changed.connect(lambda checked: widget.set_settings(
        replace(widget.get_settings(), window_capture_cursor=checked)))
    widget.scope_combo.setCurrentIndex(widget.scope_combo.findData("selected_monitor"))
    widget.cursor_checkbox.setChecked(True)
    assert modes == ["selected_monitor"] and cursors == [True]
    assert widget.get_settings() == replace(settings, mode="selected_monitor", window_capture_cursor=True)


def test_unavailable_platform_does_not_enumerate_or_rebind(qtbot, monkeypatch, session_factory):
    session, native = session_factory()
    monkeypatch.setattr(module, "supports_screen_capture", lambda: False)
    monkeypatch.setattr(module, "enumerate_monitors", lambda: pytest.fail("monitor probe"))
    widget = module.CaptureScopePicker(window_session=session)
    qtbot.addWidget(widget)
    settings = CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint)
    widget.set_settings(settings)
    widget.refresh_targets()
    assert widget.get_settings() == settings
    assert not any(call[0] == "enumerate" for call in native.calls)
