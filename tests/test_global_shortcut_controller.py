from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
import pytest

from screen_selector.tray.hotkey_session import HotkeyRequestResult, HotkeyRequestTicket
from screen_selector.tray.shortcut_controller import GlobalShortcutController
from screen_selector.tray.shortcut_definitions import GLOBAL_ACTION_DEFAULTS, definitions
from ui_common.shortcut_service import ShortcutDefinition, ShortcutService
from ui_common.shortcut_settings import GLOBAL_SHORTCUTS_ENABLED_KEY


class MemorySettings:
    def __init__(self):
        self.values = {}
        self.fail_save = False

    def get_setting(self, key, default=None, **kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return not self.fail_save


class Backend(QObject):
    hotkey_triggered = Signal(str)
    request_finished = Signal(object)
    status_changed = Signal(str, str)
    cleanup_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.readiness = "closed"
        self.error_code = ""
        self.requests = []
        self.callbacks = {}
        self.registered_hotkeys = {}
        self.stopped = False

    def request_bindings(self, bindings):
        number = len(self.requests) + 1
        ticket = HotkeyRequestTicket(number, number, 1000000000)
        self.requests.append((ticket, bindings))
        return ticket

    def complete(self, index=-1, error=""):
        ticket, bindings = self.requests[index]
        if not error:
            self.callbacks = {value[0]: value[1] for value in bindings.values()}
            self.registered_hotkeys = {key: key for key in self.callbacks}
            self.readiness = "ready" if bindings else "closed"
        ticket._complete(HotkeyRequestResult(ticket.request_id, ticket.generation,
                                             self.readiness, error))
        self.request_finished.emit(ticket)

    def cleanup_snapshot(self):
        return {"complete": not self.callbacks}

    def recover_hotkeys(self):
        return None

    def stop(self):
        self.stopped = True
        self.callbacks.clear()


@pytest.fixture
def controller(qapp):
    settings = MemorySettings()
    service = ShortcutService(settings, definitions())
    backend = Backend()
    delivered = []
    callbacks = {key: lambda key=key: delivered.append(key) for key in GLOBAL_ACTION_DEFAULTS}
    owner = GlobalShortcutController(settings, service, backend, callbacks)
    yield owner, service, backend, delivered
    owner.dispose()


def test_global_catalog_finite_conflicts_and_no_qt_registration(qapp):
    service = ShortcutService(MemorySettings(), (
        *definitions(), ShortcutDefinition("local", "F11", ("settings.editor",)),
    ))
    assert service.sequence("tray.settings") == ""
    assert service.global_enabled is True
    draft = service.bindings()
    draft["tray.stop"] = "F11"
    assert any(issue.reason == "conflict" for issue in service.validate(draft)[1])
    draft["tray.stop"] = "Ctrl+Alt+J"
    assert service.validate(draft)[1][0].reason == "unsupported"
    with pytest.raises(ValueError, match="OS owner"):
        service.bind(QAction(), "tray.screenshot")


def test_ack_failure_retains_previous_effective_and_separates_disk_status(controller):
    owner, service, backend, delivered = controller
    assert owner.snapshot()["pending"]
    assert not any(owner.snapshot()["effective"].values())
    backend.complete()
    assert owner.snapshot()["status"] == "ready"
    draft = service.bindings()
    draft["tray.screenshot"] = "Alt+F10"
    service.settings_manager.fail_save = True
    assert service.apply(draft) == (False, ())
    assert owner.snapshot()["desired"]["tray.screenshot"] == "Alt+F10"
    assert owner.snapshot()["effective"]["tray.screenshot"] == "Ctrl+Alt+S"
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert not delivered  # Pending receipts cannot dispatch a superseded action.
    backend.complete(error="hotkey_windows_registration_failed")
    assert owner.snapshot()["error"] == "hotkey_windows_registration_failed"
    assert owner.snapshot()["persistence_failed"]
    assert owner.snapshot()["effective"]["tray.screenshot"] == "Ctrl+Alt+S"
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert delivered == ["tray.screenshot"]
    assert owner.recover()
    backend.complete()
    assert owner.snapshot()["effective"]["tray.screenshot"] == "Alt+F10"
    assert owner.snapshot()["persistence_failed"]  # OS ACK does not save settings.


def test_superseded_ack_disable_reenable_and_clear(controller):
    owner, service, backend, delivered = controller
    original = backend.requests[0][0]
    assert service.apply(service.bindings(), global_enabled=False) == (True, ())
    assert not service.settings_manager.values[GLOBAL_SHORTCUTS_ENABLED_KEY]
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert not delivered
    backend.complete(0)
    assert len(backend.requests) == 2
    assert backend.requests[-1][1] == {}
    assert owner.snapshot()["status"] == "pending"
    backend.request_finished.emit(original)
    assert owner.snapshot()["status"] == "pending"
    backend.complete()
    assert owner.snapshot()["status"] == "disabled"
    assert not any(owner.snapshot()["effective"].values())
    assert service.apply(service.bindings(), global_enabled=True) == (True, ())
    backend.complete()
    draft = service.bindings()
    draft["tray.screenshot"] = ""
    assert service.apply(draft) == (True, ())
    backend.complete()
    assert "tray.screenshot" not in backend.requests[-1][1]
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert not delivered
    assert service.sequence("tray.screenshot") == ""


def test_disable_while_failed_initial_registration_has_no_effective_map(controller):
    owner, service, backend, delivered = controller
    service.apply(service.bindings(), global_enabled=False)
    backend.complete(error="hotkey_unavailable")
    assert owner.snapshot()["status"] == "disabled"
    assert not owner.snapshot()["pending"]
    assert not any(owner.snapshot()["effective"].values())
    assert len(backend.requests) == 1
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert not delivered


def test_input_diagnostic_consumes_action_timeout_cancel_and_dispose(controller, qtbot):
    owner, service, backend, delivered = controller
    assert not owner.start_diagnostic()
    backend.complete()
    assert owner.start_diagnostic()
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert owner.snapshot()["diagnostic"] == {"state": "observed", "action_id": "tray.screenshot"}
    assert not delivered
    backend.hotkey_triggered.emit("Ctrl+Alt+R")
    assert not delivered  # Queued repeats during a diagnostic remain consumed.
    owner.cancel_diagnostic()
    backend.hotkey_triggered.emit("Ctrl+Alt+R")
    assert delivered == ["tray.record"]
    assert owner.start_diagnostic(1)
    qtbot.waitUntil(lambda: owner.snapshot()["diagnostic"]["state"] == "timeout")
    assert owner.start_diagnostic()
    owner.cancel_diagnostic()
    assert owner.snapshot()["diagnostic"]["state"] == "cancelled"
    draft = service.bindings()
    draft["tray.screenshot"] = "Alt+F10"
    service.apply(draft)
    owner.dispose()
    backend.complete()
    backend.hotkey_triggered.emit("Alt+F10")
    assert owner.snapshot()["status"] == "disposed"
    assert delivered == ["tray.record"]
    assert backend.stopped


def test_backend_presets_use_backend_names_after_qt_normalization(controller):
    owner, service, backend, delivered = controller
    backend.complete()
    draft = service.bindings()
    draft["tray.screenshot"] = "Alt+Shift+E"
    assert service.apply(draft) == (True, ())
    assert backend.requests[-1][1]["tray.screenshot"][0] == "Alt+Shift+E"
    backend.complete()
    backend.hotkey_triggered.emit("Alt+Shift+E")
    assert delivered == ["tray.screenshot"]


def test_shared_hotkeys_page_can_test_cancel_and_show_delivery(controller, qtbot, monkeypatch):
    from gui.hotkeys_settings_tab import HotkeysSettingsTab
    from gui.shortcut_catalog import shortcut_rows

    class Translation(QObject):
        language_changed = Signal(str)

    translation = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_: translation)
    owner, service, backend, delivered = controller
    page = HotkeysSettingsTab(service.settings_manager, service,
                              lambda: [row for row in shortcut_rows() if row.scope == "global"],
                              global_controller=owner)
    qtbot.addWidget(page)
    assert not page.editor.test_global_button.isEnabled()
    backend.complete()
    assert page.editor.test_global_button.isEnabled()
    qtbot.mouseClick(page.editor.test_global_button, Qt.MouseButton.LeftButton)
    assert owner.snapshot()["diagnostic"]["state"] == "waiting"
    assert page.editor.cancel_global_test_button.isEnabled()
    backend.hotkey_triggered.emit("Ctrl+Alt+S")
    assert owner.snapshot()["diagnostic"]["state"] == "observed"
    assert "Снимок экрана" in page.editor.diagnostic_status.text()
    assert not delivered
    qtbot.mouseClick(page.editor.cancel_global_test_button, Qt.MouseButton.LeftButton)
    assert not owner.snapshot()["diagnostic_active"]
    owner.start_diagnostic(1)
    qtbot.waitUntil(lambda: owner.snapshot()["diagnostic"]["state"] == "timeout")
    assert page.editor.diagnostic_status.text()
