"""Recording commands must not reuse a retired Selector or a cleaned-up tray.

The existing fixture supplies a real tray/QActions and a fake hotkey manager.
Selector retirement is the published close flag, not a full project-close run;
Capture commands and the launcher are doubles. No native hooks or recording.
"""

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, Qt
from shiboken6 import isValid

from tests import test_tray_window_ownership as ownership
from tests.test_tray_window_ownership import tray as tray


State = ownership.RecordingState
Result = ownership.RecordingControlResult


def _invoke(tray, route):
    if route == "menu":
        tray._actions["tray.record"].trigger()
    else:
        action_id = {"record_hotkey": "tray.record", "pause_hotkey": "tray.pause"}[route]
        tray.hotkey_manager.hotkey_triggered.emit(tray.shortcut_controller.snapshot()["effective"][action_id])


@pytest.mark.parametrize("route", ["menu", "record_hotkey"])
def test_retired_selector_is_replaced_before_toggle(tray, qtbot, monkeypatch, route):
    old, current = ownership._Selector(State.PAUSED), ownership._Selector(State.IDLE)
    qtbot.addWidget(old)
    qtbot.addWidget(current)
    tray.set_selector_window(old)
    launch = Mock(return_value=current)
    monkeypatch.setattr(ownership.tray_module, "launch_main_window", launch)

    # Published by the real close handler only after cancellable checks. Do not
    # process events or manually refresh: exercise the gap before the next tick.
    old._selector_close_accepted = True
    assert isValid(old) and tray.selector_window is old
    _invoke(tray, route)

    old.toggle_capture_recording.assert_not_called()
    launch.assert_called_once()
    assert "refresh_existing" not in launch.call_args.kwargs
    assert not launch.call_args.kwargs.get("capture_requested", False)
    assert tray.selector_window is current
    # Preserve the existing no-window contract: open first, do not start capture.
    current.toggle_capture_recording.assert_not_called()
    assert tray._recording_status_timer.isActive()


@pytest.mark.parametrize(
    "route, initial, status, effective",
    [
        ("menu", State.IDLE, "started", State.RECORDING),
        ("record_hotkey", State.RECORDING, "paused", State.PAUSED),
        ("pause_hotkey", State.PAUSED, "resumed", State.RECORDING),
    ],
)
def test_live_hidden_owner_keeps_existing_toggle_semantics(
    tray, qtbot, monkeypatch, route, initial, status, effective
):
    window = ownership._Selector(initial)
    qtbot.addWidget(window)
    window._selector_close_accepted = False
    window.toggle_capture_recording.return_value = Result(True, status, effective)
    tray.set_selector_window(window)
    launch = Mock()
    monkeypatch.setattr(ownership.tray_module, "launch_main_window", launch)
    assert not window.isVisible()  # Hidden is not retired.

    _invoke(tray, route)

    window.toggle_capture_recording.assert_called_once_with()
    launch.assert_not_called()
    assert tray.selector_window is window


@pytest.mark.parametrize("has_selector", [False, True])
def test_queued_menu_toggle_is_inert_after_cleanup(tray, qtbot, monkeypatch, has_selector):
    window = ownership._Selector(State.PAUSED)
    qtbot.addWidget(window)
    window.toggle_capture_recording.return_value = Result(True, "resumed", State.RECORDING)
    if has_selector:
        tray.set_selector_window(window)
    launch = Mock(return_value=window)
    monkeypatch.setattr(ownership.tray_module, "launch_main_window", launch)
    tray.tray_icon.showMessage.reset_mock()
    action = tray._actions["tray.record"]
    assert action.isEnabled()
    assert QMetaObject.invokeMethod(action, "trigger", Qt.ConnectionType.QueuedConnection)
    launch.assert_not_called()
    window.toggle_capture_recording.assert_not_called()

    tray.cleanup()
    QCoreApplication.sendPostedEvents(action, QEvent.Type.MetaCall.value)

    launch.assert_not_called()
    window.toggle_capture_recording.assert_not_called()
    tray.tray_icon.showMessage.assert_not_called()
    assert not tray._recording_status_timer.isActive()


def test_failed_reopen_does_not_fall_back_to_retired_owner(tray, qtbot, monkeypatch):
    old = ownership._Selector(State.PAUSED)
    qtbot.addWidget(old)
    tray.set_selector_window(old)
    old._selector_close_accepted = True
    launch = Mock(return_value=None)
    monkeypatch.setattr(ownership.tray_module, "launch_main_window", launch)

    tray._actions["tray.record"].trigger()

    old.toggle_capture_recording.assert_not_called()
    launch.assert_called_once()
    assert tray.selector_window is None
    assert tray._recording_state() == "closed"


def test_unavailable_source_opens_capture_without_recording_or_replacing_owner(
    tray, qtbot, monkeypatch
):
    window = ownership._Selector(State.UNAVAILABLE)
    qtbot.addWidget(window)
    window.toggle_capture_recording.return_value = Result(
        False, "failed", State.UNAVAILABLE, "capture-unavailable"
    )
    tray.set_selector_window(window)
    launch = Mock(return_value=window)
    window.ensure_capture_ui = Mock()
    monkeypatch.setattr(ownership.tray_module, "launch_main_window", launch)

    tray._actions["tray.record"].trigger()

    window.toggle_capture_recording.assert_not_called()
    launch.assert_called_once()
    assert not launch.call_args.kwargs.get("capture_requested", False)
    window.ensure_capture_ui.assert_called_once_with(show=True)
    assert tray.selector_window is window


def test_pause_hotkey_does_not_open_or_start_recording_for_retired_owner(tray, qtbot, monkeypatch):
    window = ownership._Selector(State.PAUSED)
    qtbot.addWidget(window)
    tray.set_selector_window(window)
    window._selector_close_accepted = True
    launch = Mock()
    monkeypatch.setattr(ownership.tray_module, "launch_main_window", launch)
    _invoke(tray, "pause_hotkey")
    window.toggle_capture_recording.assert_not_called()
    launch.assert_not_called()
    assert tray.selector_window is None
