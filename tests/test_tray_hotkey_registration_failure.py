"""A failed OS registration must not clear unrelated process-wide hotkeys."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent

from screen_selector.tray import hotkeys


class _Backend:
    def __init__(self):
        self.callbacks = {}
        self.failed_key = None
        self.failure_mode = "persistent"

    def add(self, key, callback, **_kwargs):
        if key == self.failed_key:
            if self.failure_mode == "transient":
                self.failed_key = None
            raise RuntimeError("injected registration failure")
        self.callbacks[key] = callback
        def remover():
            if self.callbacks.get(key) is callback:
                self.callbacks.pop(key)
        remover.key = key
        return remover

    def remove(self, key):
        if callable(key):
            key()
        else:
            del self.callbacks[key]

    def clear(self):
        self.callbacks.clear()


@pytest.fixture
def registrar(qapp, monkeypatch):
    backend = _Backend()
    add = Mock(side_effect=backend.add)
    remove = Mock(side_effect=backend.remove)
    clear = Mock(side_effect=backend.clear)
    monkeypatch.setattr(hotkeys, "keyboard", SimpleNamespace(
        add_hotkey=add, remove_hotkey=remove, remove_all_hotkeys=clear,
    ))
    monkeypatch.setattr(hotkeys, "supports_global_hotkeys", lambda: True)
    monkeypatch.setattr(
        hotkeys.KeyboardHotkeyManager, "is_hotkey_registered_elsewhere", lambda *_: False
    )
    managers = []

    def make_manager():
        manager = hotkeys.KeyboardHotkeyManager(platform="windows")
        managers.append(manager)
        return manager

    yield SimpleNamespace(
        backend=backend, add=add, remove=remove, clear=clear, make_manager=make_manager
    )
    for manager in managers:
        manager.stop()


def _deliver(manager):
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)


@pytest.mark.parametrize("failure_mode", ["transient", "persistent"])
@pytest.mark.parametrize("failed_key", ["Ctrl+Alt+S", "Ctrl+Alt+R", "Ctrl+Alt+P", "F2"])
def test_failed_new_registration_preserves_other_bindings(
    registrar, failure_mode, failed_key
):
    manager = registrar.make_manager()
    other = registrar.make_manager()
    initial_key = "Ctrl+Alt+R" if failed_key == "Ctrl+Alt+S" else "Ctrl+Alt+S"
    fired, other_fired = [], []
    manager.hotkey_triggered.connect(fired.append)
    other.hotkey_triggered.connect(other_fired.append)
    assert manager.register_hotkey(initial_key, lambda: None)
    assert other.register_hotkey("Alt+F10", lambda: None)
    external_callback = Mock()
    registrar.backend.add("ctrl+shift+u", external_callback)
    before = dict(registrar.backend.callbacks)
    registered_before = dict(manager.registered_hotkeys)
    registrar.backend.failed_key = hotkeys.HOTKEY_MAPPING[failed_key]
    registrar.backend.failure_mode = failure_mode
    registrar.add.reset_mock()

    result = manager.register_hotkey(failed_key, lambda: None)

    # Both transient and persistent failures remain local: no destructive retry.
    assert registrar.backend.callbacks == before
    assert result is False
    assert manager.registered_hotkeys == registered_before
    registrar.add.assert_called_once()
    registrar.remove.assert_not_called()
    registrar.clear.assert_not_called()

    # Existing wrappers still reach real Qt receivers, not merely a bookkeeping map.
    registrar.backend.callbacks[hotkeys.HOTKEY_MAPPING[initial_key]]()
    registrar.backend.callbacks["alt+f10"]()
    registrar.backend.callbacks["ctrl+shift+u"]()
    _deliver(manager)
    _deliver(other)
    assert fired == [initial_key]
    assert other_fired == ["Alt+F10"]
    external_callback.assert_called_once_with()


@pytest.mark.parametrize("failure_mode", ["transient", "persistent"])
def test_batch_registration_continues_without_erasing_successes(registrar, failure_mode):
    manager = registrar.make_manager()
    fired = []
    manager.hotkey_triggered.connect(fired.append)
    external_callback = Mock()
    registrar.backend.add("ctrl+shift+u", external_callback)
    registrar.backend.failed_key = "ctrl+alt+r"
    registrar.backend.failure_mode = failure_mode

    registered = manager.register_all_hotkeys(
        {key: (lambda: None) for key in ("Ctrl+Alt+S", "Ctrl+Alt+R", "F2")}
    )

    assert set(registrar.backend.callbacks) == {"ctrl+shift+u", "ctrl+alt+s", "f2"}
    assert registered == ["Ctrl+Alt+S", "F2"]
    assert set(manager.registered_hotkeys) == set(registered)
    assert registrar.add.call_count == 3
    registrar.clear.assert_not_called()
    for key in registered:
        registrar.backend.callbacks[hotkeys.HOTKEY_MAPPING[key]]()
    _deliver(manager)
    assert fired == registered
    assert registrar.backend.callbacks["ctrl+shift+u"] is external_callback


def test_failed_same_key_replacement_retains_callback_and_hook(registrar):
    manager = registrar.make_manager()
    old_action, new_action = Mock(), Mock()
    manager.hotkey_triggered.connect(lambda name: manager.callbacks[name]())
    assert manager.register_hotkey("Ctrl+Alt+S", old_action)
    wrapper = registrar.backend.callbacks["ctrl+alt+s"]
    registrar.backend.failed_key = "ctrl+alt+s"
    assert manager.register_hotkey("Ctrl+Alt+S", new_action) is False
    assert manager.callbacks["Ctrl+Alt+S"] is old_action
    assert registrar.backend.callbacks["ctrl+alt+s"] is wrapper
    wrapper()
    _deliver(manager)
    old_action.assert_called_once_with()
    new_action.assert_not_called()
    registrar.remove.assert_not_called()
