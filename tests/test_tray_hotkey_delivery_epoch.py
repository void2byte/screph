"""A stopped/reset OS registration batch cannot dispatch into a later batch.

Use the production manager and Qt queue. Only keyboard's OS boundary is replaced;
this does not qualify physical hooks, layouts, or concurrent registration writers.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent

from screen_selector.tray import hotkeys


def _deliver(manager):
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)


@pytest.fixture
def registrar(qapp, monkeypatch):
    active = {}
    managers = []

    def add(key, callback, **_kwargs):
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
    monkeypatch.setattr(
        hotkeys.KeyboardHotkeyManager, "is_hotkey_registered_elsewhere", lambda *_: False
    )

    def make_manager():
        manager = hotkeys.KeyboardHotkeyManager(platform="windows")
        # The tray also resolves the current callback map after signal delivery.
        manager.hotkey_triggered.connect(lambda name: manager.callbacks[name]())
        managers.append(manager)
        return manager

    try:
        yield SimpleNamespace(
            active=active, remove=remove_hook, clear=clear_hooks, make=make_manager
        )
    finally:
        remove_hook.side_effect = remove
        for manager in managers:
            manager.stop()
            _deliver(manager)
            manager.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


@pytest.mark.parametrize("reset_method", ["stop", "unregister_all_hotkeys"])
@pytest.mark.parametrize("remove_fails", [False, True])
def test_reset_discards_old_delivery_even_when_same_key_is_registered_again(
    registrar, reset_method, remove_fails, caplog
):
    manager = registrar.make()
    old_action, new_action = Mock(), Mock()
    assert manager.register_hotkey("Ctrl+Alt+S", old_action)
    old_wrapper = registrar.active["ctrl+alt+s"]
    old_wrapper()
    _deliver(manager)
    old_action.assert_called_once_with()  # Positive control for the real Qt path.
    old_action.reset_mock()

    def remove_with_late_delivery(key):
        old_wrapper()
        _deliver(manager)  # Reentrant delivery while removal is still in progress.
        if remove_fails:
            raise RuntimeError("injected remove failure")
        if callable(key):
            key()
        else:
            del registrar.active[key]

    registrar.remove.side_effect = remove_with_late_delivery
    old_wrapper()  # Already queued before reset starts.
    getattr(manager, reset_method)()
    _deliver(manager)
    old_action.assert_not_called()
    if remove_fails:
        assert "injected remove failure" in caplog.text

    old_wrapper()  # A removed hook's worker callback can itself arrive late.
    _deliver(manager)
    old_action.assert_not_called()
    assert manager.register_hotkey("Ctrl+Alt+S", new_action)
    old_wrapper()
    _deliver(manager)
    new_action.assert_not_called()  # Same name must not revive the old batch.
    registrar.active["ctrl+alt+s"]()
    _deliver(manager)
    new_action.assert_called_once_with()
    old_action.assert_not_called()
    registrar.clear.assert_not_called()


def test_batch_replacement_drops_queued_old_action_but_not_another_manager(registrar):
    manager, other = registrar.make(), registrar.make()
    old_action, new_action, other_action = Mock(), Mock(), Mock()
    assert manager.register_hotkey("Ctrl+Alt+S", old_action)
    assert other.register_hotkey("F2", other_action)
    old_wrapper = registrar.active["ctrl+alt+s"]
    old_wrapper()
    registrar.active["f2"]()

    assert manager.register_all_hotkeys({"Ctrl+Alt+S": new_action}) == ["Ctrl+Alt+S"]
    _deliver(manager)
    _deliver(other)
    old_action.assert_not_called()
    new_action.assert_not_called()
    other_action.assert_called_once_with()
    old_wrapper()
    _deliver(manager)
    new_action.assert_not_called()
    registrar.active["ctrl+alt+s"]()
    _deliver(manager)
    new_action.assert_called_once_with()
    registrar.clear.assert_not_called()


def test_adding_another_key_keeps_pending_delivery_in_the_current_batch(registrar):
    manager = registrar.make()
    first, second = Mock(), Mock()
    assert manager.register_hotkey("Ctrl+Alt+S", first)
    registrar.active["ctrl+alt+s"]()
    assert manager.register_hotkey("Ctrl+Alt+R", second)
    registrar.active["ctrl+alt+r"]()
    _deliver(manager)
    first.assert_called_once_with()
    second.assert_called_once_with()
    registrar.remove.assert_not_called()
    registrar.clear.assert_not_called()


def test_replacing_same_name_cannot_revive_queued_or_late_previous_callback(registrar):
    manager = registrar.make()
    old_action, new_action = Mock(), Mock()
    assert manager.register_hotkey("Ctrl+Alt+S", old_action)
    old_wrapper = registrar.active["ctrl+alt+s"]
    old_wrapper()
    assert manager.register_hotkey("Ctrl+Alt+S", new_action)
    _deliver(manager)
    old_action.assert_not_called()
    new_action.assert_not_called()
    old_wrapper()
    _deliver(manager)
    new_action.assert_not_called()
    registrar.active["ctrl+alt+s"]()
    _deliver(manager)
    new_action.assert_called_once_with()
    registrar.remove.assert_called_once()


def test_windows_completed_registration_notification_is_retired_before_stop(registrar):
    manager = registrar.make()
    finished = []
    manager.request_finished.connect(finished.append)
    ticket = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", Mock())})
    assert ticket.poll().ok and manager.callbacks
    manager.stop()
    manager._poll()
    assert not finished and manager.callbacks == manager.registered_hotkeys == {}
