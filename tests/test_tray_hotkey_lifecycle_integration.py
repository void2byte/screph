"""Joint regression for registration failure, reset, and tray shutdown.

Exercise the production KeyboardHotkeyManager, Qt queue and tray receiver.
OS operations, external services and terminal actions remain controlled doubles.
No screenshots, recording, physical hooks or actual application Quit occur.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QKeySequenceEdit, QLineEdit, QVBoxLayout, QWidget

from screen_selector.tray import hotkeys
from tests import test_tray_window_ownership as ownership
from tests.test_tray_window_ownership import tray as tray
from ui_common.shortcut_recording import (
    is_shortcut_recording,
    protect_shortcut_recorder,
)
from ui_common import application_shutdown


COMMANDS = {
    "Ctrl+Alt+S": "request_screen_snip",
    "Ctrl+Alt+R": "toggle_recording",
    "Ctrl+Alt+P": "pause_recording",
}
KEYS = tuple(COMMANDS)


def _deliver(manager):
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)


@pytest.fixture
def joint_shutdown_barrier(qapp, monkeypatch):
    from shiboken6 import delete
    barrier = application_shutdown.ApplicationShutdownBarrier(qapp, exit_callback=lambda: None)
    monkeypatch.setattr(application_shutdown, "application_shutdown_barrier", lambda: barrier)
    try:
        yield barrier
    finally:
        qapp.removeEventFilter(barrier)
        barrier._timer.stop()
        delete(barrier)


@pytest.fixture
def joint(request, monkeypatch, qapp, joint_shutdown_barrier):
    active = {}
    failure = {"key": None, "transient": False}

    def add(key, callback, **kwargs):
        assert kwargs == {"suppress": False}
        if key == failure["key"]:
            if failure["transient"]:
                failure["key"] = None
            raise RuntimeError("joint injected add failure")
        active[key] = callback
        def remover():
            if active.get(key) is callback:
                active.pop(key)
        remover.key = key
        return remover

    def remove(key):
        if callable(key):
            key()
        else:
            del active[key]

    add_hook = Mock(side_effect=add)
    remove_hook = Mock(side_effect=remove)
    clear_hooks = Mock(side_effect=active.clear)
    monkeypatch.setattr(hotkeys, "keyboard", SimpleNamespace(
        add_hotkey=add_hook, remove_hotkey=remove_hook, remove_all_hotkeys=clear_hooks,
    ))
    monkeypatch.setattr(hotkeys, "supports_global_hotkeys", lambda: True)
    monkeypatch.setattr(ownership, "_Shutdown", lambda: joint_shutdown_barrier)
    monkeypatch.setattr(
        hotkeys.KeyboardHotkeyManager, "is_hotkey_registered_elsewhere", lambda *_: False
    )
    # Resolve the shared fixture only after replacing its registrar factory.
    monkeypatch.setattr(ownership, "_Hotkeys", lambda parent=None:
                        hotkeys.KeyboardHotkeyManager(parent, platform="windows"))
    commands = {
        name: Mock(name=name)
        for name in COMMANDS.values()
    }
    for name, callback in commands.items():
        monkeypatch.setattr(ownership.ScreenSelectorTrayApp, name, callback)
    owner = request.getfixturevalue("tray")
    manager = owner.hotkey_manager
    assert type(manager) is hotkeys.KeyboardHotkeyManager
    assert set(manager.registered_hotkeys) == set(KEYS)
    assert set(manager.callbacks) == set(KEYS)
    assert not is_shortcut_recording()
    return SimpleNamespace(
        owner=owner,
        manager=manager,
        active=active,
        failure=failure,
        add=add_hook,
        remove=remove_hook,
        clear=clear_hooks,
        commands=commands,
    )


def _assert_silent(joint):
    for callback in joint.commands.values():
        callback.assert_not_called()


def _assert_delivery(joint, key):
    _assert_silent(joint)
    joint.active[hotkeys.HOTKEY_MAPPING[key]]()
    _assert_silent(joint)  # Dispatch really crosses the Qt queue.
    _deliver(joint.manager)
    expected = joint.commands[COMMANDS[key]]
    expected.assert_called_once_with()
    for callback in joint.commands.values():
        if callback is not expected:
            callback.assert_not_called()
        callback.reset_mock()


@pytest.mark.parametrize("transient", [False, True])
def test_registration_failure_then_reset_keeps_real_receiver_correct(joint, transient):
    m = joint.manager
    bindings = {key: m.callbacks[key] for key in KEYS}
    for key in KEYS:
        _assert_delivery(joint, key)
    external = Mock()
    joint.active["ctrl+shift+u"] = external
    before = dict(joint.active)
    old_wrapper = joint.active["ctrl+alt+s"]
    old_wrapper()  # Pending delivery must survive failure of ANOTHER registration.
    joint.failure.update(key="alt+f10", transient=transient)
    failed_action = Mock()
    joint.add.reset_mock()
    assert m.register_hotkey("Alt+F10", failed_action) is False
    assert joint.active == before
    joint.add.assert_called_once()
    joint.clear.assert_not_called()
    _deliver(m)
    joint.commands["request_screen_snip"].assert_called_once_with()
    joint.commands["request_screen_snip"].reset_mock()

    old_wrapper()  # Now perform an intentional reset of the unchanged bindings.
    assert m.register_all_hotkeys(bindings) == list(KEYS)
    assert not joint.owner._cleanup_started
    _deliver(m)
    _assert_silent(joint)
    old_wrapper()
    _deliver(m)
    _assert_silent(joint)
    assert joint.active["ctrl+shift+u"] is external
    for key in KEYS:
        _assert_delivery(joint, key)
    failed_action.assert_not_called()
    joint.active["ctrl+shift+u"]()
    external.assert_called_once_with()
    joint.clear.assert_not_called()


@pytest.mark.parametrize("removal_fails", [False, True])
def test_real_manager_cleanup_and_receiver_guard_are_complementary(
    joint, removal_fails, caplog
):
    m, owner = joint.manager, joint.owner
    requested = Mock()
    owner.exit_requested.connect(requested)
    owner.exit_app()  # The fixture does not accept Quit or run Application shutdown.
    requested.assert_called_once_with()
    assert not owner._cleanup_started
    for key in KEYS:
        _assert_delivery(joint, key)
    old_wrapper = joint.active["ctrl+alt+s"]
    old_wrapper()

    def remove_with_delivery(key):
        old_wrapper()
        _deliver(m)  # Delivery while real unregister_all_hotkeys is executing.
        # Bypass the manager filter to exercise the receiver's own cleanup guard.
        m.hotkey_triggered.emit("Ctrl+Alt+S")
        if removal_fails and getattr(key, "key", key) == "ctrl+alt+s":
            raise RuntimeError("joint injected remove failure")
        if callable(key):
            key()
        else:
            del joint.active[key]

    joint.remove.side_effect = remove_with_delivery
    owner.cleanup()
    _deliver(m)
    assert owner._cleanup_started
    _assert_silent(joint)
    if removal_fails:
        assert "joint injected remove failure" in caplog.text
        assert "ctrl+alt+s" in joint.active  # Inert does NOT mean unhooked.
    else:
        assert not joint.active
    old_wrapper()
    _deliver(m)
    m.hotkey_triggered.emit("Ctrl+Alt+S")
    _assert_silent(joint)
    owner.cleanup()
    assert joint.remove.call_count == len(KEYS)
    joint.clear.assert_not_called()
    owner.tray_icon.hide.assert_called_once_with()


def test_shared_recorder_still_blocks_joint_delivery(joint, qtbot):
    surface = QWidget()
    qtbot.addWidget(surface)
    layout = QVBoxLayout(surface)
    ordinary, recorder = QLineEdit(surface), QKeySequenceEdit(surface)
    layout.addWidget(ordinary)
    layout.addWidget(recorder)
    protect_shortcut_recorder(recorder)
    surface.show()
    surface.activateWindow()
    ordinary.setFocus()
    qtbot.waitUntil(ordinary.hasFocus)
    _assert_delivery(joint, "Ctrl+Alt+S")
    wrapper = joint.active["ctrl+alt+s"]
    wrapper()
    recorder.setFocus()
    assert recorder.hasFocus() and is_shortcut_recording()
    _deliver(joint.manager)
    _assert_silent(joint)
    wrapper()
    ordinary.setFocus()
    qtbot.waitUntil(lambda: not is_shortcut_recording())
    _deliver(joint.manager)
    _assert_silent(joint)
    _assert_delivery(joint, "Ctrl+Alt+S")
    surface.hide()


def test_veto_keeps_tray_and_windows_hotkeys_until_shutdown_admission(joint, joint_shutdown_barrier, qapp, qtbot):
    barrier = joint_shutdown_barrier
    complete = [False]
    stopped = Mock()
    resource = object()
    barrier.retain(resource, request_stop=stopped, is_stopped=lambda: complete[0])

    class Window(QWidget):
        allow_close = False

        def closeEvent(self, event):
            event.setAccepted(self.allow_close)

    window = Window()
    qtbot.addWidget(window)
    window.show()
    try:
        assert barrier.eventFilter(qapp, QEvent(QEvent.Type.Quit))
        assert window.isVisible() and not barrier.quitting
        assert not joint.owner._shutdown_admitted and not joint.owner._cleanup_started
        assert joint.owner.tray_menu.isEnabled() and joint.owner._actions["tray.screenshot"].isEnabled()
        assert set(joint.manager.callbacks) == set(KEYS)
        stopped.assert_not_called()
        _assert_delivery(joint, "Ctrl+Alt+S")
        wrapper = joint.active["ctrl+alt+s"]
        wrapper()  # Pending delivery must retire at accepted shutdown.
        window.allow_close = True
        assert barrier.eventFilter(qapp, QEvent(QEvent.Type.Quit))
        assert barrier.quitting and not window.isVisible()
        stopped.assert_called_once_with()
        assert not joint.owner._cleanup_started and joint.owner._shutdown_admitted
        assert not joint.owner.tray_menu.isEnabled()
        assert all(not action.isEnabled() for action in joint.owner.tray_menu.actions())
        assert not joint.active and not joint.manager.callbacks
        _deliver(joint.manager)
        joint.manager.hotkey_triggered.emit("Ctrl+Alt+S")
        _assert_silent(joint)
        joint.owner._shortcut_state_changed()
        joint.owner.retranslate_ui()
        joint.owner.tray_icon.activated.emit(ownership.QSystemTrayIcon.ActivationReason.Trigger)
        assert not joint.owner._actions["tray.screenshot"].isEnabled()
        assert barrier.snapshot()["resource_count"] == 1  # Windows hooks add no async blocker.
        joint.manager.stop()
        assert joint.remove.call_count == len(KEYS)
        complete[0] = True
        barrier._poll()
    finally:
        window.allow_close = True
