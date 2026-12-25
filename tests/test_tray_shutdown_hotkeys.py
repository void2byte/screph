"""Late hotkey delivery must not restart owners after tray cleanup begins.

Reuse the existing real-Qt tray fixture. Its hotkey manager, OS icon and external
services are doubles: these tests qualify the receiver, not Windows hooks.
"""

from unittest.mock import Mock

import pytest
from PySide6.QtCore import Q_ARG, QCoreApplication, QEvent, QMetaObject, Qt

from tests.test_tray_window_ownership import tray as tray


def _queue_hotkey(manager, hotkey):
    assert QMetaObject.invokeMethod(
        manager,
        "hotkey_triggered",
        Qt.ConnectionType.QueuedConnection,
        Q_ARG(str, hotkey),
    )


def _deliver(manager):
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)


@pytest.mark.parametrize("dispatch", ["signal", "registered_callback"])
@pytest.mark.parametrize("action_id", ["tray.screenshot", "tray.settings", "tray.record", "tray.pause"])
def test_hotkey_dispatch_stops_only_when_cleanup_starts(tray, monkeypatch, dispatch, action_id):
    manager = tray.hotkey_manager
    if action_id == "tray.settings":
        draft = tray.shortcut_service.bindings()
        draft[action_id] = "Alt+F10"
        assert tray.shortcut_service.apply(draft) == (True, ())
    hotkey = tray.shortcut_controller.snapshot()["effective"][action_id]
    action = Mock()
    monkeypatch.setitem(tray.shortcut_controller._callbacks, action_id, action)
    callback = manager.callbacks[hotkey]

    def deliver():
        if dispatch == "signal":
            _queue_hotkey(manager, hotkey)
            _deliver(manager)
        else:
            callback()

    deliver()
    action.assert_called_once_with()
    action.reset_mock()
    exit_requested = Mock()
    tray.exit_requested.connect(exit_requested)
    tray.exit_app()
    exit_requested.assert_called_once_with()
    assert not tray._cleanup_started
    deliver()
    action.assert_called_once_with()
    action.reset_mock()
    # The already queued named event and a callback held by the backend are
    # both inert when stop reenters after the controller has been disposed.
    _queue_hotkey(manager, hotkey)
    manager.stop.side_effect = lambda: manager.hotkey_triggered.emit(hotkey)
    tray.cleanup()
    action.assert_not_called()
    _deliver(manager)
    callback()
    action.assert_not_called()
    deliver()
    action.assert_not_called()
    tray.cleanup()
    manager.stop.assert_called_once_with()


def test_accepted_shutdown_disables_named_delivery_before_final_cleanup(tray, monkeypatch):
    manager = tray.hotkey_manager
    action = Mock()
    monkeypatch.setitem(tray.shortcut_controller._callbacks, "tray.screenshot", action)
    _queue_hotkey(manager, "Ctrl+Alt+S")
    tray._shutdown_barrier.shutdown_started.emit()
    _deliver(manager)
    action.assert_not_called()
    assert tray._shutdown_admitted and not tray._cleanup_started
    assert not tray.tray_menu.isEnabled()
    assert not tray._recording_status_timer.isActive()
    assert tray.shortcut_controller.snapshot()["status"] == "disposed"
    tray.cleanup()
    manager.stop.assert_called_once_with()


def test_failed_backend_stop_does_not_reenable_hotkey_dispatch(tray, monkeypatch, caplog):
    manager = tray.hotkey_manager
    hotkey = tray.shortcut_controller.snapshot()["effective"]["tray.screenshot"]
    action = Mock()
    monkeypatch.setitem(tray.shortcut_controller._callbacks, "tray.screenshot", action)
    callback = manager.callbacks[hotkey]

    def fail_stop():
        manager.hotkey_triggered.emit(hotkey)
        raise RuntimeError("injected hotkey stop failure")

    manager.stop.side_effect = fail_stop
    _queue_hotkey(manager, hotkey)
    tray.cleanup()
    _deliver(manager)
    callback()
    assert tray._cleanup_started
    action.assert_not_called()
    assert "injected hotkey stop failure" in caplog.text
    tray.tray_icon.hide.assert_called_once_with()
    tray.cleanup()
    manager.stop.assert_called_once_with()
