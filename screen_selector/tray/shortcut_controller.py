"""Desired shortcut preferences and acknowledged OS bindings have separate owners."""

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ui_common.shortcut_service import normalize_sequence
from .hotkey_protocol import HOTKEY_MAPPING
from .shortcut_definitions import GLOBAL_ACTION_DEFAULTS


class GlobalShortcutController(QObject):
    """Serialize replacement ACKs, publish desired/effective state, own delivery.

    ``reload()`` reads the shared service and reconciles it with the backend.
    ``apply()`` reconciles already loaded preferences without writing settings.
    Both return a snapshot; persistence remains ShortcutService.apply's job.
    """

    changed = Signal()

    def __init__(self, settings_manager, shortcut_service, hotkey_manager,
                 callbacks, parent=None):
        super().__init__(parent)
        missing = set(GLOBAL_ACTION_DEFAULTS) - callbacks.keys()
        if missing or any(not callable(callbacks[key]) for key in GLOBAL_ACTION_DEFAULTS):
            raise ValueError("Every global action needs a callable owner")
        self.settings_manager = settings_manager
        self.shortcut_service = shortcut_service
        self.hotkey_manager = hotkey_manager
        self._callbacks = {key: callbacks[key] for key in GLOBAL_ACTION_DEFAULTS}
        self._desired = dict(GLOBAL_ACTION_DEFAULTS)
        self._effective = {key: "" for key in GLOBAL_ACTION_DEFAULTS}
        self._enabled = True
        self._ticket = None
        self._submitted = None
        self._error = ""
        self._disposed = False
        self._recovery = False
        self._diagnostic = {"state": "idle", "action_id": ""}
        self._diagnostic_timer = QTimer(self)
        self._diagnostic_timer.setSingleShot(True)
        self._diagnostic_timer.timeout.connect(self._diagnostic_timeout)
        self._backend_names = {normalize_sequence(key): key for key in HOTKEY_MAPPING}
        # Stable callback identities avoid replacing unchanged Windows handles.
        self._binding_callbacks = {
            key: self._make_callback(key) for key in GLOBAL_ACTION_DEFAULTS
        }
        shortcut_service.changed.connect(self.apply)
        hotkey_manager.request_finished.connect(self._request_finished)
        hotkey_manager.status_changed.connect(self._status_changed)
        hotkey_manager.cleanup_changed.connect(self._cleanup_changed)
        hotkey_manager.hotkey_triggered.connect(self._deliver)
        self.reload()

    def _make_callback(self, action_id):
        # Manager emits named keys; it never invokes these callbacks itself.
        return lambda: self._invoke(action_id)

    def _target(self):
        return (dict(self._desired) if self._enabled
                else {key: "" for key in GLOBAL_ACTION_DEFAULTS})

    def reload(self):
        if not self._disposed:
            self.shortcut_service.reload()
            self.apply()
        return self.snapshot()

    @Slot()
    def apply(self):
        if self._disposed:
            return self.snapshot()
        self._desired = {
            key: self.shortcut_service.sequence(key) for key in GLOBAL_ACTION_DEFAULTS
        }
        self._enabled = self.shortcut_service.global_enabled
        self.cancel_diagnostic()
        target = self._target()
        if (not self._enabled and self._ticket is None
                and not any(self._effective.values())):
            self._error = ""
        if self._ticket is None and (target != self._effective or self._error):
            self._submit(target)
        self.changed.emit()
        return self.snapshot()

    def _submit(self, target):
        self._submitted = dict(target)
        self._recovery = False
        self._error = ""
        bindings = {
            key: (self._backend_names[value], self._binding_callbacks[key])
            for key, value in target.items() if value
        }
        self._ticket = self.hotkey_manager.request_bindings(bindings)
        if self._ticket.done:
            self._request_finished(self._ticket)

    @Slot(object)
    def _request_finished(self, ticket):
        if self._disposed or ticket is not self._ticket:
            return
        result = ticket.poll()
        if result is None:
            return
        submitted = self._submitted
        was_recovery = self._recovery
        self._ticket = None
        self._submitted = None
        self._recovery = False
        if result.ok:
            self._effective = dict(submitted)
            self._error = ""
        else:
            self._error = result.error_code
        target = self._target()
        # Superseded success is never advertised as current success. Its ACK
        # still describes the real intermediate assignment for rollback.
        if target != submitted or (was_recovery and result.ok and target != self._effective):
            if not self._enabled and target == self._effective:
                # A failed initial registration installed nothing. Disabling
                # it must not try to rearm a failed helper with an empty map.
                self._error = ""
            else:
                self._submit(target)
        self.changed.emit()

    @Slot(str, str)
    def _status_changed(self, _status, error):
        if self._disposed:
            return
        if error:
            self._error = error
            self.cancel_diagnostic()
        self.changed.emit()

    @Slot(bool)
    def _cleanup_changed(self, _complete):
        if not self._disposed:
            self.changed.emit()

    def snapshot(self):
        backend_status = self.hotkey_manager.readiness
        pending = self._ticket is not None
        error = self._error or (self.hotkey_manager.error_code if self._enabled else "")
        status = ("disposed" if self._disposed else "pending" if pending
                  else "error" if error else "disabled" if not self._enabled
                  else backend_status)
        return {
            "enabled": self._enabled,
            "desired": dict(self._desired),
            "effective": dict(self._effective),
            "status": status,
            "backend_status": backend_status,
            "error": error,
            "pending": pending,
            "registration_pending": pending,
            "persistence_failed": self.shortcut_service.persistence_failed,
            "diagnostic": dict(self._diagnostic),
            "diagnostic_active": self._diagnostic_timer.isActive(),
        }

    def recover(self):
        if self._disposed or self._ticket is not None or not self._enabled:
            return False
        ticket = self.hotkey_manager.recover_hotkeys()
        if ticket is None:
            # Windows has no helper to recover; retry staged registration.
            if (self.hotkey_manager.readiness == "ready"
                    or self.hotkey_manager.cleanup_snapshot().get("complete") is True):
                self._submit(self._target())
                self.changed.emit()
                return True
            self._error = "hotkey_cleanup_incomplete"
            self.changed.emit()
            return False
        self._ticket = ticket
        self._submitted = dict(self._effective)
        self._recovery = True
        self._error = ""
        if ticket.done:
            self._request_finished(ticket)
        self.changed.emit()
        return True

    @Slot(str)
    def _deliver(self, sequence):
        if self._disposed or not self._enabled or self._ticket is not None:
            return
        sequence = normalize_sequence(sequence)
        for key, value in self._effective.items():
            if value and sequence == value:
                self._invoke(key)
                return

    def _invoke(self, action_id):
        if self._disposed or not self._enabled or self._ticket is not None:
            return
        if self._diagnostic_timer.isActive():
            if self._diagnostic["state"] == "waiting":
                self._diagnostic = {"state": "observed", "action_id": action_id}
                self.changed.emit()
            return
        self._callbacks[action_id]()

    def start_diagnostic(self, timeout_ms=10000):
        """Observe the next named action for at most 30s, consuming its command."""
        if (self._disposed or not self._enabled or self._ticket is not None
                or self.hotkey_manager.readiness != "ready"
                or not any(self._effective.values())):
            return False
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 30000:
            raise ValueError("Diagnostic timeout must be between 1 and 30000 ms")
        self._diagnostic = {"state": "waiting", "action_id": ""}
        self._diagnostic_timer.start(timeout_ms)
        self.changed.emit()
        return True

    def cancel_diagnostic(self):
        self._diagnostic_timer.stop()
        if self._diagnostic["state"] == "waiting":
            self._diagnostic = {"state": "cancelled", "action_id": ""}
            self.changed.emit()

    @Slot()
    def _diagnostic_timeout(self):
        if self._diagnostic["state"] == "waiting":
            self._diagnostic = {"state": "timeout", "action_id": ""}
        self.changed.emit()

    def dispose(self):
        if self._disposed:
            return
        self.cancel_diagnostic()
        self._disposed = True
        self._ticket = None
        self._effective = {key: "" for key in GLOBAL_ACTION_DEFAULTS}
        self.shortcut_service.changed.disconnect(self.apply)
        for signal, slot in (
            (self.hotkey_manager.request_finished, self._request_finished),
            (self.hotkey_manager.status_changed, self._status_changed),
            (self.hotkey_manager.cleanup_changed, self._cleanup_changed),
            (self.hotkey_manager.hotkey_triggered, self._deliver),
        ):
            signal.disconnect(slot)
        self.hotkey_manager.stop()
        self.changed.emit()
