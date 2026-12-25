"""Process-wide, generation-fenced input emergency stop; no GUI or device I/O."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
import os
import math
import threading
import time
from typing import Callable
from uuid import uuid4
import weakref

from .errors import InputEmulationError
from .pause import InputPauseController
from ..input_warning import InputWarning
from screph_process.messages import translate


class InputEmergencyStopped(InputEmulationError):
    """This command was discarded and must never be replayed after Continue."""


@dataclass(frozen=True)
class InputSafetyTicket:
    generation: int
    warning_ms: int


@dataclass(frozen=True)
class InputSafetyStatus:
    state: str
    generation: int
    reason: str
    ready: bool
    platform_status: str
    release_status: str
    release_receipts: tuple
    discarded_commands: int
    execution_name: str
    finish_scope: str
    finish_status: str
    execution_ref: dict
    active_clients: int
    phase: str
    remaining_ms: int
    armed: bool

    def to_dict(self):
        return asdict(self)


_TICKET = ContextVar("screph_input_safety_ticket", default=None)
ESCAPE_STOP, CHORD_STOP = "Escape x3", "Ctrl+Alt+Pause"  # the reasons of a stop by the keys


class EscapePressDetector:
    """Only reserved physical key edges are retained, never typed content."""
    def __init__(self, panic: Callable[[str], None], *, now=time.monotonic, window=2.0):
        self._panic, self._now, self._window = panic, now, window
        self._held = set()
        self._escapes = deque(maxlen=3)
        self._last_pause = float("-inf")

    def feed(self, key: str, down: bool, *, injected=False):
        if injected or key not in {"escape", "control", "alt", "pause", "control_left", "control_right", "alt_left", "alt_right"}:
            return
        if not down:
            self._held.discard(key)
            return
        if key == "pause":
            now = self._now()
            # Pause/Break may be make-only. Treat each separated make as a
            # pulse, without retaining a key that can never receive break.
            if now - self._last_pause < .3:
                return
            self._last_pause = now
            if ({"control", "control_left", "control_right"} & self._held and
                    {"alt", "alt_left", "alt_right"} & self._held):
                self._escapes.clear()
                self._panic(CHORD_STOP)
            return
        if key in self._held:
            return
        self._held.add(key)
        if key == "escape":
            now = self._now()
            while self._escapes and now - self._escapes[0] > self._window:
                self._escapes.popleft()
            self._escapes.append(now)
            if len(self._escapes) == 3:
                self._escapes.clear()
                self._panic(ESCAPE_STOP)


class InputSafetyCoordinator:
    """One process owns the latch, even when every input consumer is closed."""
    def __init__(self, *, platform_factory=None, _clock=time.monotonic):
        self._lock = threading.RLock()
        self.changed = threading.Event()
        self._wake = threading.Event()
        self._state, self._generation, self._reason = "ready", 0, ""
        self._platform_status, self._ready = "not_started", False
        self._platform_factory, self._platform = platform_factory, None
        self._starting = False
        self._release_status, self._receipts = "not_needed", ()
        self._participants = weakref.WeakSet()
        self._receivers = weakref.WeakSet()
        self._key_listeners = []
        self._inflight = 0
        self._visible = threading.Condition(self._lock)
        self._warning_ms = 0
        self._clock = _clock
        self.pause = InputPauseController()
        self._control_presentation = None
        self._warning_requested = False
        self._warning_shown_at = None
        self._arm_deadline = None
        self._discarded = 0
        self._dialog_id = ""
        self._dialog_requested_visible = False
        self._native_dialog_visible = False
        self._close_requested = False
        self._execution_name, self._finish_scope = "Input execution", "input_execution"
        self._finish_callback, self._finish_status = None, "not_requested"
        self._execution_ref = {"process_id": os.getpid(), "run_id": uuid4().hex}
        self._worker = None
        self._release_started = 0.0

    def register(self, participant):
        with self._lock:
            self._participants.add(participant)

    def set_control_presentation(self, read_phase):
        """Display an enclosing owner's passive control state alongside the native pause."""
        if read_phase is not None and not callable(read_phase):
            raise TypeError("A control presentation requires a phase reader")
        with self._lock:
            self._control_presentation = read_phase

    def enable_cursor_takeover(self, enabled=True, *, pause_on_focus_loss=False):
        """Trusted execution host opts into idle pointer takeover observation.

        Configure before the first input action. This neither admits input nor
        clears a pause or the emergency latch; no new native hook is installed.
        """
        with self._lock:
            self.pause.enable_cursor_takeover(enabled,pause_on_focus_loss=pause_on_focus_loss)

    def sample_cursor_takeover(self):
        """Passive sample from the existing action/control lane."""
        with self._lock:
            if self._state != "ready" or not self.pause.cursor_takeover_enabled:
                return
            from screph_input.input_devices import desktop
            was_paused = self.pause.requested.is_set()
            self.pause.observe_cursor(desktop.cursor_position())
            if (self.pause.focus_loss_enabled and not self.pause.requested.is_set()
                    and self.pause.resume_target is not None
                    and desktop.foreground_identity() != self.pause.resume_target):
                self.pause.request("focus_lost")
            if not was_paused and self.pause.requested.is_set():
                self.changed.set()

    def platform_failed(self, detail):
        from screph_input.input_log import note
        note("input safety platform failed, latching: %s", detail, level=40)
        with self._lock:
            self._ready = False
            self._platform_status = "unavailable: " + str(detail)[:400]
        self.latch("input_safety_not_ready")

    def register_execution_owner(self, *, name, finish_callback, scope="input_execution"):
        if not isinstance(name, str) or not name.strip() or not callable(finish_callback):
            raise ValueError("An execution name and trusted finish callback are required")
        if scope not in {"input_execution", "standalone_process"}:
            raise ValueError("Unknown execution finish scope")
        with self._lock:
            if self._finish_callback is not None:
                raise InputEmulationError("Input execution owner is already registered")
            self._execution_name, self._finish_scope = name[:200], scope
            self._finish_callback = finish_callback
            if scope == "standalone_process":
                import psutil
                self._execution_ref["process_create_time"] = psutil.Process(os.getpid()).create_time()

    def ensure_ready(self):
        with self._lock:
            if self._platform_status == "not_started" and not self._starting:
                self._starting = True
                start = True
            else:
                start = False
        if start:
            try:
                if self._platform_factory is None:
                    from screph_input.safety_ui import create_input_safety_host
                    host = create_input_safety_host(self)
                else:
                    host = self._platform_factory(self)
                with self._lock:
                    self._platform = host
                host.start()
            except Exception as exc:
                with self._lock:
                    self._platform_status = "unavailable: " + str(exc)[:400]
                    self._ready = False
                self.latch("input_safety_not_ready")
            else:
                with self._lock:
                    if not self._platform_status.startswith("unavailable"):
                        self._platform, self._platform_status, self._ready = host, "ready", True
            finally:
                with self._lock:
                    self._starting = False
        with self._lock:
            if not self._ready:
                raise InputEmergencyStopped("Input safety observer/indicator is not ready: " + self._platform_status)

    def capture_ticket(self, *, receiver=None, cancel_event=None):
        ticket = self.reserve_ticket(receiver=receiver)
        self.ensure_ready()
        self.wait_until_armed(ticket, cancel_event=cancel_event)
        return ticket

    def reserve_ticket(self, *, receiver=None, warning=InputWarning()):
        """Capture a queued owner's generation without starting native UI on Qt."""
        duration = warning.effective_ms()
        receiver = self if receiver is None else receiver
        with self._lock:
            self._check_locked(None)
            if not self._receivers and self._warning_requested:
                self._end_admission_locked()
            if self._warning_requested and duration != self._warning_ms:
                # Never shorten another receiver's warning, interrupt a queue or clear a pause.
                if (self._inflight or len(self._receivers) != 1 or receiver not in self._receivers
                        or not self._admission_locked()[2] or self.pause.requested.is_set()):
                    raise InputEmulationError("Input warning cannot change during an active or shared admission")
                self._end_admission_locked()
            self._receivers.add(receiver)
            if not self._warning_requested:
                self._warning_ms = duration
                self._warning_requested = True
                self._warning_shown_at = self._arm_deadline = None
                self._request_warning_locked()
            return InputSafetyTicket(self._generation, self._warning_ms)

    @contextmanager
    def operation_scope(self, receiver, cancel_event, warning, prepared):
        """Pin the generation before any wait for UI, transport or another action."""
        with self._lock:
            ticket = prepared or self.reserve_ticket(receiver=receiver, warning=warning)
            self._inflight += 1
        try:
            if prepared is None:
                self.ensure_ready()
                self.wait_until_armed(ticket, cancel_event=cancel_event)
            self.check_admission(ticket)
            with self.command_scope(ticket):
                yield
        finally:
            with self._lock:
                self._inflight -= 1

    def _request_warning_locked(self):
        if self._platform is not None:
            try:
                self._platform.request_warning(self._generation)
            except Exception as exc:
                self.platform_failed(str(exc))
                self.service_latch()
                raise InputEmergencyStopped("Input warning presentation could not be scheduled") from exc

    def _end_admission_locked(self):
        self._generation += 1
        self._warning_requested = False
        self._warning_shown_at = self._arm_deadline = None
        self.changed.set()

    def stop_receiving(self, receiver):
        with self._lock:
            self._receivers.discard(receiver)
            if not self._receivers and self._state == "ready" and self._warning_requested:
                self._end_admission_locked()

    def publish_warning_visible(self, generation):
        """Native lane calls only after show plus compositor completion."""
        with self._lock:
            if (generation == self._generation and self._state == "ready" and
                    self._warning_requested and self._warning_shown_at is None):
                self._warning_shown_at = self._clock()
                self._arm_deadline = self._warning_shown_at + self._warning_ms / 1000
                self._visible.notify_all()
                self.changed.set()

    def _admission_locked(self):
        if self._state != "ready":
            return self._state, 0, False
        if not self._ready and self._platform_status.startswith("unavailable"):
            return "unavailable", 0, False
        if not self._warning_requested:
            return "idle", 0, False
        if self._arm_deadline is None:
            return "preparing", self._warning_ms, False
        remaining = max(0, math.ceil((self._arm_deadline - self._clock()) * 1000))
        return ("warning", remaining, False) if remaining else ("armed", 0, True)

    def wait_until_armed(self, ticket, *, cancel_event=None, deadline=None):
        while True:
            if ((cancel_event is not None and cancel_event.is_set())
                    or (deadline is not None and time.monotonic() >= deadline)):
                from .errors import InputCancelled
                raise InputCancelled("Input operation was cancelled before admission")
            self.check(ticket)
            with self._lock:
                phase, remaining, armed = self._admission_locked()
                if armed:
                    return
                if not self._ready:
                    raise InputEmergencyStopped("Input safety observer/indicator is not ready")
                self._visible.wait(min(.025, remaining / 1000) if phase == "warning" else .025)

    def _check_locked(self, ticket):
        if self._state != "ready" or (ticket is not None and ticket.generation != self._generation):
            self._discarded += 1
            raise InputEmergencyStopped("Input command discarded by emergency stop; no replay is permitted")

    def check(self, ticket=None):
        with self._lock:
            self._check_locked(ticket if ticket is not None else _TICKET.get())

    def check_admission(self, ticket):
        """Process-local gate for cooperative checkpoints between effects.

        The latch, generation, observer readiness and the configured warning are
        all verified here. Only the native presentation probe of check_dispatch is
        left out: it stays at the effect boundary, once per report or key event,
        instead of several times around the same report.
        """
        with self._lock:
            self._check_locked(ticket)
            if not self._ready:
                raise InputEmergencyStopped("Input safety observer/indicator is not ready")
            if not self._admission_locked()[2]:
                raise InputEmergencyStopped("Input warning visibility and countdown are not confirmed")

    def check_dispatch(self, ticket):
        with self._lock:
            self.check_admission(ticket)
            platform = self._platform
        try:
            platform.assert_dispatch_ready()
        except Exception as exc:
            self.platform_failed(str(exc))
            self.service_latch()
            raise InputEmergencyStopped("Input safety native ownership is unavailable") from exc
        self.check(ticket)

    @contextmanager
    def command_scope(self, ticket):
        self.check(ticket)
        token = _TICKET.set(ticket)
        try:
            yield
        finally:
            _TICKET.reset(token)

    def wait(self, seconds, *, cancel_event=None):
        # On Windows/Python 3.12 monotonic is GetTickCount64 (15.625 ms),
        # and Event.wait rounds our 6-8 ms trajectory samples to OS ticks.
        # QPC plus stdlib's high-resolution sleep preserves pacing; check
        # revocation/cancellation between bounded cooperative sleep slices.
        deadline = time.perf_counter() + seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                from .errors import InputCancelled
                raise InputCancelled("Input operation was cancelled")
            self.check()
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.005))

    def toggle_pause(self):
        with self._lock:
            if self._state == "ready" and self._receivers:
                self.pause.toggle_manual()
                self.changed.set()

    def subscribe_stop_keys(self, listener):
        """Tell a program that the person pressed the emergency keys, so that it stops more than input.

        ``listener(reason)`` hears ``CHORD_STOP`` at every press and ``ESCAPE_STOP`` only while input
        is open in this process: in other windows Escape is an ordinary key. It is called from the
        keyboard observer and must return at once, without files and windows. Returns the unsubscribing call.
        """
        with self._lock:
            self._key_listeners.append(listener)
        def unsubscribe():
            with self._lock:
                if listener in self._key_listeners:
                    self._key_listeners.remove(listener)
        return unsubscribe

    def latch_by_keys(self, reason):
        """Only for the observer of the keyboard: the person pressed the emergency keys."""
        # This path must stay suitable for a low-level hook: no native I/O/UI.
        with self._lock:
            # The receivers leave as soon as the latch reaches them, so this is the moment to look.
            told = reason == CHORD_STOP or (self._state == "ready" and self._receivers)
            listeners = tuple(self._key_listeners) if told else ()
        self.latch(reason)
        for listener in listeners:
            try:
                listener(reason)
            except Exception as error:  # An escaping error would end the observer of the keys.
                from screph_input.input_log import note
                note("a listener of the emergency keys failed: %r", error, level=40)

    def latch(self, reason="operator_stop"):
        with self._lock:
            if self._state != "ready":
                return
            self.pause.reset()
            self._state, self._reason = "latched", str(reason)[:200]
            self._generation += 1
            self._dialog_id = uuid4().hex
            self._dialog_requested_visible, self._close_requested = True, False
            self._native_dialog_visible = False
            self._release_status, self._receipts = "pending", ()
            self._release_started = time.monotonic()
            self._wake.set()
            self.changed.set()

    def service_latch(self):
        """Called by the platform/control lane, never from the keyboard hook."""
        with self._lock:
            if self._state != "latched" or self._release_status != "pending" or self._worker is not None:
                return
            participants = tuple(self._participants)
            from screph_input.input_log import note
            note("input safety latched: reason=%s platform=%s participants=%d; releasing input",
                 self._reason, self._platform_status, len(participants), level=40)
            self._worker = threading.Thread(target=self._release, args=(participants,),
                                            name="input-emergency-release", daemon=True)
            self._worker.start()

    def _release(self, participants):
        receipts = []
        for owner in participants:
            try:
                receipt = owner.release_for_emergency()
            except Exception as exc:
                receipt = {"status": "unknown", "detail": str(exc)[:500]}
            receipts.append(receipt)
        safe = all(row["status"] in {"confirmed", "not_open"} for row in receipts)
        with self._lock:
            self._receipts = tuple(receipts)
            self._release_status = "confirmed" if safe else "unknown"
            self.changed.set()

    def status(self):
        with self._lock:
            release_status = self._release_status
            if release_status == "pending" and time.monotonic() - self._release_started > 2:
                release_status = "pending_native_io"
            phase, remaining_ms, armed = self._admission_locked()
            reason = self._reason
            if self._state == "ready" and self.pause.requested.is_set():
                paused = self.pause.status()
                reason = paused["reason"]
                # Native presentation needs preparing to publish the visible
                # warning receipt. Keep its full countdown observable even if
                # pause arrives before admission; action checkpoints service
                # the independent pause gate after admission completes.
                if phase not in {"preparing", "warning"}:
                    phase, remaining_ms = paused["phase"], paused["remaining_ms"]
                armed = False
            if (self._state == "ready" and self._control_presentation is not None
                    and phase not in {"preparing", "warning", "manual_pause"}):
                control_phase = self._control_presentation()
                if control_phase is not None:
                    phase, remaining_ms = control_phase, 0
                    armed = False
            return InputSafetyStatus(self._state, self._generation, reason, self._ready,
                self._platform_status, release_status, tuple(dict(row) for row in self._receipts),
                self._discarded, self._execution_name, self._finish_scope, self._finish_status,
                dict(self._execution_ref), len(self._receivers), phase, remaining_ms, armed)

    def describe_dialog(self):
        self.service_latch()
        with self._lock:
            status = self.status()
            return {"dialog_id": self._dialog_id, "generation": status.generation,
                "execution_ref": dict(status.execution_ref), "state": status.state,
                "pending": status.state == "latched", "visible": self._native_dialog_visible,
                "close_requested": self._close_requested, "presentation_requested": self._dialog_requested_visible,
                "title": "Input emergency stop", "instructions": translate(
                    "AutomationMessages",
                    "Esc ×3 или Ctrl+Alt+Pause. Новые команды отклоняются до явного "
                    "решения оператора.",
                ),
                "execution_name": status.execution_name, "release_status": status.release_status,
                "buttons": [{"id": "continue", "label": translate(
                    "AutomationMessages",
                    "Продолжить принимать данные",
                ),
                             "enabled": status.state == "latched" and status.ready and status.release_status == "confirmed"},
                            {"id": "finish", "label": translate(
                                "AutomationMessages",
                                "Завершить процесс",
                            ) if status.finish_scope == "standalone_process"
                            else translate("AutomationMessages", "Завершить выполнение ввода"), "enabled": status.state == "latched"},
                            {"id": "close", "label": translate("AutomationMessages", "Закрыть"), "enabled": status.state in {"latched", "finished"}
                             and not self._close_requested}]}

    def publish_dialog_visibility(self, generation, visible):
        with self._lock:
            if generation == self._generation:
                self._native_dialog_visible = bool(visible)

    def resolve_dialog(self, *, dialog_id, generation, button):
        """Explicit operator control; never called by normal input clients."""
        if type(generation) is not int or not isinstance(dialog_id, str):
            raise ValueError("Exact emergency dialog identity and generation are required")
        self.service_latch()
        with self._lock:
            if (self._state not in {"latched", "finished"} or generation != self._generation
                    or not dialog_id or dialog_id != self._dialog_id):
                raise InputEmulationError("Emergency dialog is stale or no longer pending")
            if button == "close":
                self._dialog_requested_visible, self._close_requested = False, True
                self.changed.set()
                return {"status": "close_requested", "dialog": self.describe_dialog(), "safety": self.status().to_dict()}
            if self._state != "latched":
                raise InputEmulationError("Emergency decision is no longer pending")
            if button == "continue":
                if not self._ready or self._release_status != "confirmed":
                    raise InputEmulationError("Input release/observer is unconfirmed; Continue is blocked")
                try:
                    self._platform.assert_dispatch_ready()
                except Exception as exc:
                    self.platform_failed(str(exc))
                    raise InputEmulationError("Input safety native ownership is unavailable; Continue is blocked") from exc
                self._state, self._reason = "ready", ""
                self._generation += 1
                self._worker = None
                self._wake.clear()
                self._dialog_requested_visible = False
                self._warning_requested = bool(self._receivers)
                self._warning_shown_at = self._arm_deadline = None
                if self._warning_requested:
                    self._request_warning_locked()
                self.changed.set()
                return {"status": "applied", "dialog": self.describe_dialog(), "safety": self.status().to_dict()}
            if button != "finish":
                raise ValueError("Unknown emergency dialog button")
            self._state, self._finish_status = "finished", "waiting_for_release"
            self._generation += 1
            callback = self._finish_callback
            worker = self._worker
            self.changed.set()
        def finish():
            if worker is not None:
                worker.join()
            with self._lock:
                if self._release_status != "confirmed":
                    self._finish_status = "blocked_release_unknown"
                    self.changed.set()
                    return
                self._finish_status = "requested" if callback is not None else "input_execution_finished"
            try:
                if callback is not None:
                    if self._finish_scope == "standalone_process":
                        import psutil
                        if (self._execution_ref["process_id"] != os.getpid() or
                            psutil.Process(os.getpid()).create_time() != self._execution_ref["process_create_time"]):
                            raise InputEmulationError("Standalone execution process identity changed")
                    callback()
            except Exception as exc:
                with self._lock:
                    self._finish_status = "failed: " + str(exc)[:300]
            self.changed.set()
        threading.Thread(target=finish, name="input-owner-finish", daemon=True).start()
        return {"status": "applied", "dialog": self.describe_dialog(), "safety": self.status().to_dict()}


_GLOBAL = InputSafetyCoordinator()


def input_safety_coordinator():
    return _GLOBAL


def check_input_admission():
    """Checkpoint between effects: everything except the native presentation probe."""
    ticket = _TICKET.get()
    if ticket is None:
        raise InputEmergencyStopped("Input effect requires an owned input execution; use the public InputController/GuiActuator")
    _GLOBAL.check_admission(ticket)


def check_input_dispatch():
    """Effects require an execution ticket captured before waiting on I/O."""
    ticket = _TICKET.get()
    if ticket is None:
        raise InputEmergencyStopped("Input effect requires an owned input execution; use the public InputController/GuiActuator")
    _GLOBAL.check_dispatch(ticket)
