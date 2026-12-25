"""Qt-free asynchronous ownership of a contained X11 shortcut helper.

Public methods enqueue bytes or inspect bounded transport state. They never
invoke X11. A retired process remains strongly owned until cleanup proves that
the process, streams, containment and I/O thread have all been released.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
from pathlib import Path
import sys
import threading
import time
import uuid

from .hotkey_protocol import (
    MAX_COUNTER, MAX_HOTKEY_EVENTS, MAX_HOTKEY_MESSAGE_BYTES,
    MAX_HOTKEY_STDOUT_BYTES, HotkeyProtocolError, decode_message,
    encode_command, validate_bindings,
)

MAX_HOTKEY_REQUESTS = 8
MAX_HOTKEY_TIMEOUT = 30.0
_STOP_GRACE = .25


@dataclass(frozen=True, slots=True)
class HotkeyRequestResult:
    request_id: int
    generation: int
    readiness: str = "closed"
    error_code: str = ""
    terminal: bool = False
    observation_epoch: int = 0

    @property
    def ok(self):
        return not self.error_code


@dataclass(frozen=True, slots=True)
class HotkeyRequestTicket:
    request_id: int
    generation: int
    deadline: float
    _lock: object = field(default_factory=threading.Lock, repr=False, compare=False)
    _result: list = field(default_factory=lambda: [None], repr=False, compare=False)

    def __bool__(self):
        raise TypeError("A hotkey request is pending until its result is polled")

    @property
    def done(self):
        return self.poll() is not None

    def poll(self) -> HotkeyRequestResult | None:
        with self._lock:
            return self._result[0]

    def _complete(self, result):
        with self._lock:
            if self._result[0] is None:
                self._result[0] = result


@dataclass(frozen=True, slots=True)
class HotkeyActionEvent:
    action_id: str
    request_id: int
    generation: int
    observation_epoch: int


@dataclass(frozen=True, slots=True)
class _Request:
    ticket: HotkeyRequestTicket
    bindings: dict


class _TransportLease:
    def __init__(self, transport):
        self.transport = transport
        self._lock = threading.Lock()
        self._kill_at = None

    def retire(self, *, grace):
        with self._lock:
            deadline = time.monotonic() + grace
            self._kill_at = min(self._kill_at, deadline) if self._kill_at is not None else deadline
        if grace == 0:
            self.transport.kill()

    def progress(self):
        with self._lock:
            due = self._kill_at is not None and time.monotonic() >= self._kill_at
        if due:
            self.transport.kill()
        snapshot = self.transport.snapshot()
        cleanup = snapshot.get("cleanup")
        complete = (
            type(cleanup) is dict and cleanup.get("complete") is True
            and snapshot.get("thread_alive") is False
        )
        return snapshot, complete


_leases = set()
_leases_lock = threading.Lock()
_lease_reaper = None


def _retain(lease):
    global _lease_reaper
    with _leases_lock:
        _leases.add(lease)
        if _lease_reaper is None:
            _lease_reaper = threading.Thread(
                target=_reap_leases, name="x11-hotkey-cleanup-owner", daemon=True)
            _lease_reaper.start()


def _reap_leases():
    global _lease_reaper
    while True:
        with _leases_lock:
            if not _leases:
                _lease_reaper = None
                return
            current = tuple(_leases)
        for lease in current:
            try:
                _snapshot, complete = lease.progress()
            except Exception:
                complete = False
            if complete:
                with _leases_lock:
                    _leases.discard(lease)
        time.sleep(.02)


def _transport(command):
    from screph_process.pipe_transport import BoundedProcessTransport
    return BoundedProcessTransport(
        command, max_command_bytes=MAX_HOTKEY_MESSAGE_BYTES,
        max_stdout_bytes=MAX_HOTKEY_STDOUT_BYTES)


def helper_command():
    """Choose a fixed source/packaged entrypoint without a cwd fallback."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return (sys.executable, "--screph-x11-hotkeys-worker")
    entry = Path(__file__).resolve().parents[2] / "main.py"
    return (sys.executable, str(entry), "--screph-x11-hotkeys-worker")


class LinuxHotkeySession:
    """One helper authority, bounded requests, explicit recovery after release."""

    def __init__(self, *, transport_factory=None, command=None, clock=None):
        self._transport_factory = transport_factory or _transport
        self._command = tuple(command) if command is not None else helper_command()
        self._clock = clock or time.monotonic
        self._session_id = uuid.uuid4().hex
        self._counter = 0
        self._lease = None
        self._queue = deque()
        self._inflight = None
        self._buffer = bytearray()
        self._active_bindings = {}
        self._active_request_id = 0
        self._active_generation = 0
        self._observation_epoch = 0
        self._dispatch_blocked = False
        self._readiness = "closed"
        self._state = "new"
        self._error_code = ""

    @property
    def readiness(self):
        return self._readiness

    @property
    def generation(self):
        return self._active_generation

    @property
    def observation_epoch(self):
        return self._observation_epoch

    @property
    def error_code(self):
        return self._error_code

    @property
    def accepting(self):
        return self._state in {"new", "starting", "active"}

    def _ticket(self, timeout):
        if (type(timeout) not in {int, float} or not math.isfinite(timeout)
                or not 0 < timeout <= MAX_HOTKEY_TIMEOUT):
            raise ValueError("Hotkey timeout must be finite and between 0 and 30 seconds")
        self._counter += 1
        if self._counter > MAX_COUNTER:
            raise RuntimeError("Hotkey request counter exhausted")
        return HotkeyRequestTicket(self._counter, self._counter, self._clock() + timeout)

    def replace_bindings(self, bindings, *, timeout=5.0):
        ticket = self._ticket(timeout)
        try:
            bindings = validate_bindings(bindings)
        except HotkeyProtocolError:
            ticket._complete(HotkeyRequestResult(
                ticket.request_id, ticket.generation, self._readiness, "x11_bindings_invalid"))
            return ticket
        if self._state in {"stopping", "stopped", "failed"}:
            ticket._complete(HotkeyRequestResult(
                ticket.request_id, ticket.generation, self._readiness, "hotkey_recovery_required"))
            return ticket
        if len(self._queue) + int(self._inflight is not None) >= MAX_HOTKEY_REQUESTS:
            ticket._complete(HotkeyRequestResult(
                ticket.request_id, ticket.generation, self._readiness, "hotkey_queue_full"))
            return ticket
        self._queue.append(_Request(ticket, bindings))
        if self._lease is None:
            try:
                transport = self._transport_factory(self._command)
                self._lease = _TransportLease(transport)
                # Retain before launch; partial start must keep its resource owner.
                _retain(self._lease)
                self._state = "starting"
                transport.start()
            except Exception:
                self._fail("hotkey_transport_failed")
                return ticket
        self._send_next()
        return ticket

    def _send_next(self):
        if self._inflight is not None or not self._queue or self._state in {"failed", "stopping", "stopped"}:
            return
        request = self._queue.popleft()
        self._inflight = request
        op = "open" if self._active_request_id == 0 else "replace"
        try:
            self._lease.transport.send(encode_command({
                "op": op, "session_id": self._session_id,
                "request_id": request.ticket.request_id,
                "generation": request.ticket.generation, "bindings": request.bindings,
            }))
        except Exception:
            self._fail("hotkey_transport_failed")

    def suspend_dispatch(self):
        """A focus transition invalidates delivery immediately, before any I/O."""
        self._dispatch_blocked = True

    def resume_dispatch(self, generation):
        if (type(generation) is int and generation == self._active_generation
                and self._state == "active"):
            self._dispatch_blocked = False
            return True
        return False

    def fail_focus_barrier(self):
        """Keep an unproved mute/rearm barrier closed until explicit recovery."""
        if self.accepting:
            self._fail("hotkey_focus_barrier_failed")

    def _fail(self, code):
        self._dispatch_blocked = True
        self._active_generation = 0
        self._readiness = "closed"
        self._state = "failed"
        self._error_code = code
        requests = tuple(self._queue) + ((self._inflight,) if self._inflight is not None else ())
        self._queue.clear()
        self._inflight = None
        self._buffer.clear()
        for request in requests:
            request.ticket._complete(HotkeyRequestResult(
                request.ticket.request_id, request.ticket.generation,
                error_code=code, terminal=True))
        if self._lease is not None:
            self._lease.retire(grace=0)

    def _message(self, message, events):
        if message["session_id"] != self._session_id:
            raise HotkeyProtocolError()
        kind = message["kind"]
        identity = (message["request_id"], message["generation"])
        active = (self._active_request_id, self._active_generation)
        if kind == "ack":
            pending = self._inflight
            if pending is None or identity != (pending.ticket.request_id, pending.ticket.generation):
                if message["request_id"] <= self._active_request_id:
                    return
                raise HotkeyProtocolError()
            readiness = message["readiness"]
            if ((pending.bindings and readiness not in {"ready", "arming"})
                    or (not pending.bindings and readiness != "muted")):
                raise HotkeyProtocolError()
            observation_epoch = message["observation_epoch"]
            if observation_epoch <= self._observation_epoch:
                raise HotkeyProtocolError()
            self._active_bindings = pending.bindings
            self._active_request_id, self._active_generation = identity
            self._observation_epoch = observation_epoch
            self._readiness = readiness
            self._state = "active"
            self._inflight = None
            pending.ticket._complete(HotkeyRequestResult(
                *identity, readiness, observation_epoch=observation_epoch))
        elif kind == "error":
            pending = self._inflight
            if pending is None or identity != (pending.ticket.request_id, pending.ticket.generation):
                if identity != active:
                    if message["request_id"] < self._active_request_id:
                        return
                    raise HotkeyProtocolError()
            if message["terminal"] or message["code"] != "x11_bindings_invalid":
                self._fail(message["code"])
            elif pending is not None:
                self._inflight = None
                pending.ticket._complete(HotkeyRequestResult(
                    *identity, self._readiness, message["code"]))
        elif identity != active:
            if message["request_id"] <= self._active_request_id:
                return  # Old generations cannot adopt the current callbacks.
            raise HotkeyProtocolError()
        elif kind == "status":
            readiness = message["readiness"]
            if ((self._active_bindings and readiness not in {"ready", "arming"})
                    or (not self._active_bindings and readiness != "muted")):
                raise HotkeyProtocolError()
            observation_epoch = message["observation_epoch"]
            if (observation_epoch < self._observation_epoch
                    or (observation_epoch == self._observation_epoch
                        and (self._readiness, readiness) != ("arming", "ready"))):
                raise HotkeyProtocolError()
            self._observation_epoch = observation_epoch
            self._readiness = readiness
        elif kind == "event":
            observation_epoch = message["observation_epoch"]
            if observation_epoch < self._observation_epoch:
                return
            if observation_epoch > self._observation_epoch:
                raise HotkeyProtocolError()
            if message["action_id"] not in self._active_bindings:
                raise HotkeyProtocolError()
            if self._readiness == "ready" and not self._dispatch_blocked:
                events.append(HotkeyActionEvent(message["action_id"], *identity, observation_epoch))
                if len(events) > MAX_HOTKEY_EVENTS:
                    raise HotkeyProtocolError()

    def poll(self) -> tuple[HotkeyActionEvent, ...]:
        """Advance tickets and return a bounded batch without blocking for I/O."""
        if self._lease is None:
            return ()
        if self._state in {"stopping", "stopped", "failed"}:
            self._lease.transport.drain()
            _snapshot, complete = self._lease.progress()
            if complete and self._state == "stopping":
                self._state = "stopped"
            return ()
        events = []
        try:
            # A buffered late ACK must not erase the deadline of its ticket.
            if self._requests_expired():
                self._fail("hotkey_request_timeout")
                return ()
            raw, stderr_bytes = self._lease.transport.drain()
            if stderr_bytes:
                raise HotkeyProtocolError()
            self._buffer.extend(raw)
            if len(self._buffer) > MAX_HOTKEY_STDOUT_BYTES:
                raise HotkeyProtocolError()
            messages = 0
            while b"\n" in self._buffer:
                end = self._buffer.index(b"\n") + 1
                packet = bytes(self._buffer[:end])
                del self._buffer[:end]
                if self._requests_expired():
                    self._fail("hotkey_request_timeout")
                    return ()
                self._message(decode_message(packet), events)
                messages += 1
                if self._state == "failed":
                    return ()
                if messages > 128:
                    raise HotkeyProtocolError()
            if len(self._buffer) > MAX_HOTKEY_MESSAGE_BYTES:
                raise HotkeyProtocolError()
            if self._requests_expired():
                self._fail("hotkey_request_timeout")
                return ()
            snapshot, _complete = self._lease.progress()
            if snapshot.get("error"):
                self._fail("hotkey_transport_failed")
                return ()
            if snapshot.get("exit_code") is not None:
                self._fail("hotkey_worker_exited")
                return ()
        except Exception:
            self._fail("hotkey_protocol_failed")
            return ()
        self._send_next()
        # An ACK or native observation reset later in the same batch retires
        # earlier actions, including ready->ready layout changes.
        if self._readiness != "ready" or self._dispatch_blocked:
            return ()
        return tuple(event for event in events
                     if event.generation == self._active_generation
                     and event.observation_epoch == self._observation_epoch)

    def _requests_expired(self):
        requests = tuple(self._queue) + ((self._inflight,) if self._inflight is not None else ())
        now = self._clock()
        return any(now >= request.ticket.deadline for request in requests)

    def stop(self):
        if self._state in {"stopping", "stopped", "failed"}:
            return
        # Invalidate before send, close, kill or reentrant callbacks.
        self._dispatch_blocked = True
        self._active_generation = 0
        self._readiness = "closed"
        self._state = "stopping"
        requests = tuple(self._queue) + ((self._inflight,) if self._inflight is not None else ())
        self._queue.clear()
        self._inflight = None
        self._buffer.clear()
        for request in requests:
            request.ticket._complete(HotkeyRequestResult(
                request.ticket.request_id, request.ticket.generation,
                error_code="hotkey_cancelled", terminal=True))
        if self._lease is None:
            self._state = "stopped"
            return
        self._counter += 1
        try:
            self._lease.transport.send(encode_command({
                "op": "stop", "session_id": self._session_id,
                "request_id": self._counter, "generation": self._counter,
            }))
            self._lease.retire(grace=_STOP_GRACE)
        except Exception:
            self._lease.retire(grace=0)

    def cleanup_snapshot(self):
        if self._lease is None:
            return {"complete": True, "state": self._state, "error_code": self._error_code,
                    "transport": None}
        snapshot, complete = self._lease.progress()
        return {"complete": complete, "state": self._state,
                "error_code": self._error_code, "transport": snapshot}

    def recover(self):
        """Explicit recovery is admitted only after proven process release."""
        if self._state not in {"stopped", "stopping", "failed"}:
            return False
        if not self.cleanup_snapshot()["complete"]:
            return False
        self._lease = None
        self._session_id = uuid.uuid4().hex
        self._counter = 0
        self._active_request_id = 0
        self._active_generation = 0
        self._active_bindings = {}
        self._observation_epoch = 0
        self._dispatch_blocked = True
        self._readiness = "closed"
        self._state = "new"
        self._error_code = ""
        return True

    def __del__(self):
        try:
            self.stop()
        except Exception:
            pass  # The transport lease still owns any unproved resources.
