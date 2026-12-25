"""Contained XI2 observer entrypoint: finite actions, never raw input IPC."""
from __future__ import annotations

import os
from queue import Empty, Full, Queue
import signal
import sys
import threading

from .hotkey_protocol import (
    MAX_COUNTER, MAX_HOTKEY_EVENTS, MAX_HOTKEY_MESSAGE_BYTES, HotkeyProtocolError,
    READINESS, decode_command, encode_message, safe_error,
)


class _CommandReader:
    """Only bounded framed input; it never calls the native connection."""

    def __init__(self, reader):
        self.queue = Queue(maxsize=2)
        self.done = threading.Event()
        self.failed = threading.Event()
        self._reader = reader
        self.thread = threading.Thread(target=self._read, name="x11-hotkey-commands", daemon=True)
        self.thread.start()

    def _read(self):
        try:
            while True:
                raw = self._reader.readline(MAX_HOTKEY_MESSAGE_BYTES + 1)
                if not raw:
                    break
                command = decode_command(raw)
                try:
                    self.queue.put_nowait(command)
                except Full:
                    raise HotkeyProtocolError("hotkey_bad_command")
        except Exception:
            self.failed.set()
        finally:
            self.done.set()

    def next(self):
        try:
            return self.queue.get_nowait()
        except Empty:
            return None


def serve(factory, *, reader=None, writer=None, parent_guard=None, command_reader_factory=None):
    """Wait for the contained parent's first command before constructing X11."""
    reader = sys.stdin.buffer if reader is None else reader
    writer = sys.stdout.buffer if writer is None else writer
    guard = parent_guard or (lambda: True)
    command_reader_factory = command_reader_factory or _CommandReader
    connection = None
    source = None
    session_id = None
    last_request = 0
    last_generation = 0
    active = None
    bindings = {}
    readiness = "closed"
    observation_epoch = 0
    command = None
    failed = False

    def send(kind, context, **values):
        packet = encode_message({
            "kind": kind,
            **{key: context[key] for key in ("session_id", "request_id", "generation")},
            **values,
        })
        pending = memoryview(packet)
        while pending:
            written = writer.write(pending)
            if type(written) is not int or not 0 < written <= len(pending):
                raise HotkeyProtocolError("hotkey_output_failed")
            pending = pending[written:]
        writer.flush()

    def checked_readiness():
        value = connection.readiness
        if type(value) is not str or value not in READINESS:
            raise HotkeyProtocolError()
        if ((bindings and value not in {"arming", "ready"})
                or (not bindings and value != "muted")):
            raise HotkeyProtocolError()
        return value

    def checked_observation_epoch(*, must_advance=False):
        value = connection.observation_epoch
        if (type(value) is not int or not 1 <= value <= MAX_COUNTER
                or value < observation_epoch
                or (must_advance and value == observation_epoch)):
            raise HotkeyProtocolError()
        return value

    def execute():
        nonlocal connection, active, bindings, readiness, observation_epoch, session_id, last_request, last_generation
        if (command["request_id"] <= last_request or command["generation"] <= last_generation
                or (session_id is not None and command["session_id"] != session_id)):
            raise HotkeyProtocolError("hotkey_bad_command")
        last_request, last_generation = command["request_id"], command["generation"]
        session_id = command["session_id"]
        op = command["op"]
        if op == "stop":
            if connection is not None:
                try:
                    connection.close()
                except Exception as exc:
                    raise HotkeyProtocolError("hotkey_native_cleanup_failed") from exc
                observation_epoch = checked_observation_epoch(must_advance=True)
                connection = None
            send("ack", command, readiness="closed", observation_epoch=max(1, observation_epoch))
            return True
        if not guard():
            raise HotkeyProtocolError("hotkey_parent_guard_failed")
        if op == "open":
            if connection is not None:
                raise HotkeyProtocolError("hotkey_bad_command")
            connection = factory()
            connection.open(command["bindings"])
        elif connection is None:
            raise HotkeyProtocolError("hotkey_bad_command")
        else:
            connection.replace_bindings(command["bindings"])
        # Native replacement validates before changing the old named assignment.
        bindings = dict(command["bindings"])
        readiness = checked_readiness()
        observation_epoch = checked_observation_epoch(must_advance=True)
        active = command
        send("ack", command, readiness=readiness, observation_epoch=observation_epoch)
        return False

    try:
        # The transport sends this frame only after containment is confirmed.
        raw = reader.readline(MAX_HOTKEY_MESSAGE_BYTES + 1)
        if not raw:
            return 0
        command = decode_command(raw)
        if command["op"] not in {"open", "stop"}:
            raise HotkeyProtocolError("hotkey_bad_command")
        if execute():
            return 0
        source = command_reader_factory(reader)
        while True:
            if source.failed.is_set():
                raise HotkeyProtocolError("hotkey_bad_command")
            command = source.next()
            if command is not None:
                try:
                    if execute():
                        break
                except Exception as exc:
                    code = safe_error(exc)
                    terminal = code != "x11_bindings_invalid" or active is None
                    send("error", command, code=code, terminal=terminal)
                    if terminal:
                        failed = True
                        break
                continue
            if source.done.is_set():
                break
            if not guard():
                raise HotkeyProtocolError("hotkey_parent_guard_failed")
            actions = connection.poll(.01)
            current = checked_readiness()
            current_epoch = checked_observation_epoch()
            if (current_epoch == observation_epoch and current != readiness
                    and (readiness, current) != ("arming", "ready")):
                raise HotkeyProtocolError()
            if current != readiness or current_epoch != observation_epoch:
                readiness = current
                observation_epoch = current_epoch
                send("status", active, readiness=readiness, observation_epoch=observation_epoch)
            if (type(actions) is not tuple or len(actions) > MAX_HOTKEY_EVENTS
                    or any(type(action) is not str or action not in bindings for action in actions)
                    or (actions and readiness != "ready")):
                raise HotkeyProtocolError()
            for action in actions:
                send("event", active, action_id=action, observation_epoch=observation_epoch)
    except Exception as exc:
        failed = True
        context = command or active
        if context is not None:
            try:
                send("error", context, code=safe_error(exc), terminal=True)
            except Exception:
                pass  # Partial output is terminal; the parent retains cleanup.
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                failed = True
    return int(failed)


def _parent_death_guard():
    """Linux helper death is tied to its creating parent thread before X11 I/O."""
    if not sys.platform.startswith("linux"):
        raise HotkeyProtocolError("hotkey_parent_guard_failed")
    import ctypes
    parent = os.getppid()
    if parent <= 1:
        raise HotkeyProtocolError("hotkey_parent_guard_failed")
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    prctl.restype = ctypes.c_int
    if prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
        raise HotkeyProtocolError("hotkey_parent_guard_failed")
    return lambda: os.getppid() == parent


def _connection():
    from .x11_hotkey_connection import X11HotkeyConnection
    return X11HotkeyConnection(worker_process=True)


def worker_main():
    try:
        guard = _parent_death_guard()
    except Exception:
        return 1
    return serve(_connection, parent_guard=guard)
