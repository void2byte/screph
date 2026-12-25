"""Queued Qt facade for Windows keyboard hooks and a contained X11 observer."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import logging
import time
import weakref

from screph_process.platform_support import current_platform, supports_global_hotkeys

# Linux never imports keyboard (which can inspect raw input devices).
if current_platform() == "windows" and supports_global_hotkeys():
    import keyboard
else:
    keyboard = None

from PySide6.QtCore import QCoreApplication, QObject, Signal, QMetaObject, Qt, Q_ARG, Slot, QThread, QTimer
from shiboken6 import isValid
from ui_common.shortcut_recording import (
    shortcut_recording_observer, shortcut_recording_snapshot,
)
from .hotkey_protocol import HOTKEY_MAPPING, MAX_HOTKEY_BINDINGS, HotkeyProtocolError, validate_bindings
from .hotkey_session import (
    MAX_HOTKEY_REQUESTS, HotkeyRequestResult, HotkeyRequestTicket, LinuxHotkeySession,
)

logger = logging.getLogger(__name__)


def _barrier_usable(barrier):
    if barrier is None or not isValid(barrier):
        return False
    app = QCoreApplication.instance()
    if app is None or not isValid(app):
        return False
    app_thread = app.thread()
    return (app_thread is not None and QThread.currentThread() is app_thread
            and barrier.thread() is app_thread)


def _release_session(session, barrier):
    # QApplication can delete its barrier before an externally owned manager.
    # Its pure session and retained lease remain usable after all Qt owners die.
    if _barrier_usable(barrier):
        barrier.release(session)
    else:
        session.stop()


@dataclass(frozen=True)
class _Pending:
    ticket: HotkeyRequestTicket
    bindings: dict
    focus_epoch: int
    user_request: bool
    facade_epoch: int


class KeyboardHotkeyManager(QObject):
    """One named-action assignment, with explicit asynchronous registration ACKs.

    ``request_bindings`` is the production API on both platforms. The synchronous
    Windows registration seam remains for hook regressions and explicitly rejects
    Linux: a pending request can never masquerade as successful registration.
    """

    hotkey_triggered = Signal(str)
    request_finished = Signal(object)
    status_changed = Signal(str, str)
    cleanup_changed = Signal(bool)

    def __init__(self, parent=None, *, session_factory=None, platform=None):
        super().__init__(parent)
        self._platform = platform or current_platform()
        self._session_factory = session_factory or LinuxHotkeySession
        self._session = None
        from ui_common.application_shutdown import application_shutdown_barrier
        self._shutdown_barrier = application_shutdown_barrier()
        self._shutdown_barrier.shutdown_started.connect(self.stop)
        self._stop_started = False
        self.callbacks = {}
        self.registered_hotkeys = {}
        self._bindings = {}
        self._requested_bindings = {}
        # Initial registration can fail before any committed assignment exists.
        # Recovery keeps that declaration; a failed replacement keeps the last
        # successfully committed declaration instead.
        self._intended_bindings = {}
        self._windows_handles = {}
        self._retired_windows_handles = []
        self._registration_generations = {}
        self._serial = 0
        self._delivery_epoch = 0
        self._native_generation = 0
        self._latest_native_request = 0
        self._latest_user_request = 0
        self._pending = deque()
        self._notifications = deque()
        self._last_status = None
        self._last_cleanup = None
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(20)
        self._poll_timer.timeout.connect(self._poll)
        observer = shortcut_recording_observer()
        observer.changed.connect(self._on_recorder_focus_changed)

    @property
    def available(self):
        return supports_global_hotkeys() and (
            (self._platform == "windows" and keyboard is not None)
            or self._platform == "linux")

    @property
    def readiness(self):
        if not self.available:
            return "unsupported"
        if self._session is not None:
            return self._session.readiness
        return "ready" if self.registered_hotkeys else "closed"

    @property
    def error_code(self):
        if not self.available:
            return "hotkey_unavailable"
        return self._session.error_code if self._session is not None else ""

    def _next_serial(self):
        self._serial += 1
        return self._serial

    def _completed_ticket(self, code="", readiness=None):
        identity = self._next_serial()
        ticket = HotkeyRequestTicket(identity, identity, time.monotonic())
        ticket._complete(HotkeyRequestResult(
            identity, identity, readiness or self.readiness, code))
        return ticket

    def _notify(self, ticket):
        if len(self._notifications) < MAX_HOTKEY_REQUESTS:
            self._notifications.append((ticket, self._delivery_epoch))
            self._poll_timer.start()
        # Rejected tickets remain directly pollable even if notification capacity
        # is exhausted. No unbounded callback or request history is retained.
        return ticket

    @staticmethod
    def _validate_action_callbacks(bindings):
        if type(bindings) is not dict or len(bindings) > MAX_HOTKEY_BINDINGS:
            raise HotkeyProtocolError("x11_bindings_invalid")
        shortcuts = {}
        for action, value in bindings.items():
            if type(value) is not tuple or len(value) != 2 or not callable(value[1]):
                raise HotkeyProtocolError("hotkey_callback_invalid")
            shortcuts[action] = value[0]
        validate_bindings(shortcuts)
        return dict(bindings), shortcuts

    def request_bindings(self, bindings):
        """Replace action_id -> (finite shortcut, callback); poll the returned ACK."""
        if self._shutdown_barrier is not None and (
            not _barrier_usable(self._shutdown_barrier) or self._shutdown_barrier.quitting
        ):
            self.stop()
            return self._completed_ticket("hotkey_cancelled")
        if len(self._pending) + len(self._notifications) >= MAX_HOTKEY_REQUESTS:
            return self._completed_ticket("hotkey_queue_full")
        try:
            bindings, _shortcuts = self._validate_action_callbacks(bindings)
        except HotkeyProtocolError as exc:
            return self._notify(self._completed_ticket(exc.code))
        if not self.available:
            return self._notify(self._completed_ticket("hotkey_unavailable"))
        if self._platform == "windows":
            ticket = self._apply_windows_bindings(bindings)
            return self._notify(ticket)
        return self._request_linux(bindings, user_request=True)

    def _request_linux(self, bindings, *, user_request):
        if self._session is None:
            self._session = self._session_factory()
            session = self._session
            self._shutdown_barrier.retain(
                session, request_stop=session.stop,
                is_stopped=lambda session=session: session.cleanup_snapshot().get("complete") is True,
            )
            # The destroyed receiver owns no Qt API. A deleted manager cannot
            # strand its helper or its asynchronous transport cleanup owner.
            self.destroyed.connect(
                lambda *_args, session=session, barrier=self._shutdown_barrier: _release_session(session, barrier)
            )
        recording, focus_epoch = shortcut_recording_snapshot()
        shortcuts = {} if recording else {action: value[0] for action, value in bindings.items()}
        ticket = self._session.replace_bindings(shortcuts)
        self._latest_native_request = ticket.request_id
        if user_request:
            self._requested_bindings = dict(bindings)
            self._latest_user_request = ticket.request_id
            if not self._bindings:
                self._intended_bindings = dict(bindings)
            self._stop_started = False
        self._pending.append(_Pending(ticket, dict(bindings), focus_epoch, user_request, self._delivery_epoch))
        self._poll_timer.start()
        return ticket

    @Slot(bool, int)
    def _on_recorder_focus_changed(self, _recording, _focus_epoch):
        if self._session is None or not self._session.accepting:
            return
        # Enter and exit can both happen between timer ticks. Direct focus
        # notification invalidates the old generation and queues mute then rearm.
        self._session.suspend_dispatch()
        if len(self._pending) < MAX_HOTKEY_REQUESTS:
            ticket = self._request_linux(self._requested_bindings, user_request=False)
            if ticket.done and not ticket.poll().ok:
                self._session.fail_focus_barrier()
        else:
            # A saturated control queue cannot prove the native mute/rearm
            # barrier; cancellation keeps delivery closed until explicit recovery.
            self._session.fail_focus_barrier()
        if self._session.error_code:
            _release_session(self._session, self._shutdown_barrier)
            self._poll_timer.start()

    def _apply_windows_bindings(self, bindings):
        changed = {
            action: value for action, value in bindings.items()
            if action not in self._bindings or self._bindings[action] != value
        }
        staged = {}
        tokens = {}
        try:
            for action, (name, _callback) in changed.items():
                token = self._next_serial()
                tokens[name] = token
                staged[name] = self._add_windows_binding(name, token)
        except Exception as exc:
            logger.error("Windows hotkey registration failed: %s", exc)
            for handle in staged.values():
                self._remove_windows_handle(handle)
            return self._completed_ticket("hotkey_windows_registration_failed")

        previous = dict(self._windows_handles)
        desired_names = {value[0] for value in bindings.values()}
        replaced_names = set(staged)
        # Commit before native removal: reentrant/late old wrappers are inert.
        self._bindings = dict(bindings)
        self._requested_bindings = dict(bindings)
        self._intended_bindings = dict(bindings)
        self._stop_started = False
        self.callbacks = {name: callback for name, callback in bindings.values()}
        self.registered_hotkeys = {name: HOTKEY_MAPPING[name] for name in desired_names}
        self._windows_handles = {
            name: (staged[name] if name in staged else previous[name]) for name in desired_names
        }
        self._registration_generations = {
            name: (tokens[name] if name in tokens else self._registration_generations[name])
            for name in desired_names
        }
        for name, handle in previous.items():
            if name not in desired_names or name in replaced_names:
                self._remove_windows_handle(handle)
        return self._completed_ticket(readiness=self.readiness)

    def _add_windows_binding(self, name, token):
        manager_ref = weakref.ref(self)
        delivery_epoch = str(self._delivery_epoch)
        registration_generation = str(token)

        def callback_wrapper():
            recording, focus_epoch = shortcut_recording_snapshot()
            manager = manager_ref()
            if recording or manager is None:
                return False
            try:
                QMetaObject.invokeMethod(
                    manager, "_emit_hotkey_triggered", Qt.ConnectionType.QueuedConnection,
                    Q_ARG(str, name), Q_ARG(str, delivery_epoch),
                    Q_ARG(str, registration_generation), Q_ARG(str, str(focus_epoch)),
                )
            except RuntimeError:
                pass  # Qt already destroyed the weakly referenced receiver.
            return False

        handle = keyboard.add_hotkey(HOTKEY_MAPPING[name], callback_wrapper, suppress=False)
        # keyboard's returned remover identifies exactly this registration. A
        # string removal could accidentally remove its newer same-key successor.
        return handle if callable(handle) else HOTKEY_MAPPING[name]

    def _remove_windows_handle(self, handle):
        try:
            keyboard.remove_hotkey(handle)
            return True
        except Exception as exc:
            self._retired_windows_handles.append(handle)
            logger.error("Windows hotkey removal failed: %s", exc)
            return False

    @Slot(str, str, str, str)
    def _emit_hotkey_triggered(self, name, delivery_epoch, registration_generation, focus_epoch):
        recording, current_focus_epoch = shortcut_recording_snapshot()
        if (recording or focus_epoch != str(current_focus_epoch)
                or delivery_epoch != str(self._delivery_epoch)
                or registration_generation != str(self._registration_generations.get(name))):
            return
        self.hotkey_triggered.emit(name)

    @Slot(str, str, str, str, str)
    def _emit_linux_action(self, action_id, generation, observation_epoch, focus_epoch, facade_epoch):
        recording, current_focus_epoch = shortcut_recording_snapshot()
        if (recording or focus_epoch != str(current_focus_epoch)
                or facade_epoch != str(self._delivery_epoch)
                or generation != str(self._native_generation)
                or self._session is None or generation != str(self._session.generation)
                or observation_epoch != str(self._session.observation_epoch)
                or self._session.readiness != "ready"):
            return
        binding = self._bindings.get(action_id)
        if binding is not None:
            self.hotkey_triggered.emit(binding[0])

    def _poll(self):
        events = self._session.poll() if self._session is not None else ()
        ready = []
        if self._session is not None and not self._session.accepting:
            failures = [pending.ticket for pending in self._pending
                        if pending.user_request and pending.ticket.done and not pending.ticket.poll().ok]
            self._retire_receipts()
            ready.extend((ticket, self._delivery_epoch) for ticket in failures)
            if not self._session.error_code:
                self.callbacks.clear()
                self.registered_hotkeys.clear()
                self._bindings.clear()
                self._requested_bindings.clear()
                self._intended_bindings.clear()
            else:
                self._requested_bindings = dict(self._intended_bindings)
        if self._session is not None and self._session.error_code:
            _release_session(self._session, self._shutdown_barrier)
        while self._pending and self._pending[0].ticket.done:
            pending = self._pending.popleft()
            if pending.facade_epoch != self._delivery_epoch:
                continue
            result = pending.ticket.poll()
            if result.ok:
                self._native_generation = result.generation
                if pending.user_request:
                    self._bindings = pending.bindings
                    self._intended_bindings = dict(pending.bindings)
                    self.callbacks = {name: callback for name, callback in pending.bindings.values()}
                    self.registered_hotkeys = {name: HOTKEY_MAPPING[name] for name in self.callbacks}
                recording, focus_epoch = shortcut_recording_snapshot()
                if (not recording and pending.focus_epoch == focus_epoch
                        and result.request_id == self._latest_native_request):
                    self._session.resume_dispatch(result.generation)
            elif pending.user_request and result.request_id == self._latest_user_request:
                self._requested_bindings = dict(self._intended_bindings)
            if pending.user_request:
                ready.append((pending.ticket, pending.facade_epoch))
        _recording, focus_epoch = shortcut_recording_snapshot()
        for event in events:
            QMetaObject.invokeMethod(
                self, "_emit_linux_action", Qt.ConnectionType.QueuedConnection,
                Q_ARG(str, event.action_id), Q_ARG(str, str(event.generation)),
                Q_ARG(str, str(event.observation_epoch)),
                Q_ARG(str, str(focus_epoch)), Q_ARG(str, str(self._delivery_epoch)),
            )
        ready.extend(self._notifications)
        self._notifications.clear()
        for ticket, epoch in ready:
            if epoch == self._delivery_epoch and not (
                self._shutdown_barrier is not None and self._shutdown_barrier.quitting
            ):
                self.request_finished.emit(ticket)
        status = self.readiness, self.error_code
        if status != self._last_status:
            self._last_status = status
            self.status_changed.emit(*status)
        complete = self.cleanup_snapshot()["complete"]
        if complete != self._last_cleanup:
            self._last_cleanup = complete
            self.cleanup_changed.emit(complete)
        if not self._pending and not self._notifications and (
            self._session is None or (self._session.readiness == "closed" and complete)
        ):
            self._poll_timer.stop()

    def register_hotkey(self, name, callback_func=None):
        """Windows-only synchronous test seam; Linux must use request_bindings."""
        if self._platform != "windows" or not self.available or name not in HOTKEY_MAPPING:
            return False
        if not _barrier_usable(self._shutdown_barrier) or self._shutdown_barrier.quitting:
            self.stop()
            return False
        callback = callback_func if callback_func is not None else self.callbacks.get(name)
        if not callable(callback):
            return False
        token = self._next_serial()
        try:
            handle = self._add_windows_binding(name, token)
        except Exception as exc:
            logger.error("Windows hotkey registration failed: %s", exc)
            return False
        old_handle = self._windows_handles.get(name)
        self.callbacks[name] = callback
        self.registered_hotkeys[name] = HOTKEY_MAPPING[name]
        self._windows_handles[name] = handle
        self._registration_generations[name] = token
        action_id = "shortcut." + str(list(HOTKEY_MAPPING).index(name))
        self._bindings[action_id] = (name, callback)
        self._requested_bindings = dict(self._bindings)
        self._intended_bindings = dict(self._bindings)
        self._stop_started = False
        if old_handle is not None:
            self._remove_windows_handle(old_handle)
        return True

    def register_all_hotkeys(self, hotkey_dict):
        self.unregister_all_hotkeys()
        return [name for name, callback in hotkey_dict.items() if self.register_hotkey(name, callback)]

    def is_hotkey_registered_elsewhere(self, hotkey):
        # The passive backend makes no exclusive ownership/conflict promise.
        # Keep the old Windows test seam inert rather than probing private hooks.
        return False

    def unregister_all_hotkeys(self):
        self._retire_receipts()
        handles = tuple(self._windows_handles.values())
        self._windows_handles.clear()
        self._registration_generations.clear()
        self.callbacks.clear()
        self.registered_hotkeys.clear()
        self._bindings.clear()
        self._requested_bindings.clear()
        self._intended_bindings.clear()
        if self._session is not None:
            _release_session(self._session, self._shutdown_barrier)
            self._poll_timer.start()
        for handle in handles:
            self._remove_windows_handle(handle)

    def _retire_receipts(self):
        self._delivery_epoch += 1
        self._native_generation = 0
        self._pending.clear()
        self._notifications.clear()

    @Slot()
    def stop(self):
        if self._stop_started:
            return
        self._stop_started = True
        self.unregister_all_hotkeys()

    def recover_hotkeys(self):
        """Explicit user action; never restart a helper before cleanup proof."""
        if (self._session is None or not _barrier_usable(self._shutdown_barrier)
                or self._shutdown_barrier.quitting
                or not self._session.recover()):
            return None
        # Retire at recovery admission itself: the facade need not have polled
        # the failed/stopped session before its next helper reuses generation 1.
        self._retire_receipts()
        self._stop_started = False
        session = self._session
        self._shutdown_barrier.forget(session)
        self._shutdown_barrier.retain(
            session, request_stop=session.stop,
            is_stopped=lambda session=session: session.cleanup_snapshot().get("complete") is True,
        )
        self._session.suspend_dispatch()
        return self._request_linux(self._intended_bindings, user_request=True)

    def cleanup_snapshot(self):
        if self._session is not None:
            return self._session.cleanup_snapshot()
        return {"complete": not self._windows_handles and not self._retired_windows_handles,
                "state": self.readiness, "error_code": self.error_code, "transport": None}
