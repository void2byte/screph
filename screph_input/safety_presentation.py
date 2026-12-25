"""Share one native input warning and emergency keyboard observer across a supervised process tree.

The supervisor owns presentation only. The child retains its real input coordinator,
admission countdown, emergency release and resume decisions. Its native presentation
ticket is valid only for this launch; losing the link fails closed.

A live peer is not a lost link: on a loaded machine either process can be
descheduled for seconds. Connecting has its own short deadline; an exchange waits up
to _EXCHANGE_TIMEOUT_S on both sides. Every dispatch still waits for the launcher's
answer, so a slow answer only delays an effect and never admits one the launcher has
stopped. A closed connection, a peer that exits or a rejected ticket fails closed at
once.
"""
from __future__ import annotations

import atexit
from collections import deque
from contextlib import contextmanager
import hmac
import json
import os
import secrets
import socket
import socketserver
import sys
import threading
import time
from types import SimpleNamespace

ENVIRONMENT = "SCREPH_INPUT_SESSION_PRESENTATION"
_LIMIT = 65536
_STATUS_FIELDS = ("state", "generation", "phase", "remaining_ms", "execution_name",
                  "release_status", "finish_status", "active_clients")
_CONNECT_TIMEOUT_S = 5
_EXCHANGE_TIMEOUT_S = 30
# A poll period or answer longer than this is logged with its parts.
_SLOW_LINK_S = 2


def _send(stream, message):
    data = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(data) >= _LIMIT:
        raise ValueError("Input presentation message too large")
    stream.write(data + b"\n")
    stream.flush()


def _receive(stream):
    data = stream.readline(_LIMIT)
    if not data:
        raise EOFError("Input presentation connection closed")
    if not data.endswith(b"\n"):
        raise ValueError("Incomplete input presentation message")
    return json.loads(data)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True


class _PidHandle:
    """An open reference to one Linux process; a reused process number cannot replace it."""

    def __init__(self, pid):
        self._fd = os.pidfd_open(pid)

    def exited(self):
        import select
        return bool(select.select([self._fd], [], [], 0)[0])

    def Close(self):
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)


def _process_handle(pid):
    if sys.platform.startswith("linux"):
        return _PidHandle(pid)
    import win32api
    import win32con
    return win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)


def _exited(handle):
    if sys.platform.startswith("linux"):
        return handle.exited()
    import win32event
    status = win32event.WaitForSingleObject(handle, 0)
    if status not in (win32event.WAIT_OBJECT_0, win32event.WAIT_TIMEOUT):
        raise RuntimeError("Cannot verify the input presentation owner's exit")
    return status == win32event.WAIT_OBJECT_0


class _Handler(socketserver.StreamRequestHandler):
    timeout = _EXCHANGE_TIMEOUT_S

    def handle(self):
        # The child asks this thread before every input report. Answered at
        # normal priority on a loaded machine, each answer stalls the cursor.
        from screph_input.input_devices.thread_priority import input_pacing_priority
        try:
            with input_pacing_priority():
                while True:
                    _send(self.wfile, self.server.owner.exchange(_receive(self.rfile)))
        except EOFError:
            # The child closed its connection: the normal end of every child process.
            return
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            from .input_log import note
            note("presentation server: connection from %s ended: %s: %s", self.client_address,
                 type(error).__name__, error, level=30)
            return


class SupervisedInputPresentation:
    """One warning window from launcher startup through the last child and server wait."""

    def __init__(self, *, stop, label, monitor_device=None):
        self._stop = stop
        self._label, self._device = label, monitor_device
        self._lock = threading.RLock()
        self._stop_requested = threading.Event()
        self._stop_delivered = False
        self._closing = False
        self._owner = None
        self._child_pid = None
        self._child_handle = None
        self._generation = 0
        self._commands = deque()
        self._seq = 0
        self._state, self._dialog = {}, {}
        self._panic = False
        self._paused = False
        self._synced_pause = False
        self._host = self._server = self._thread = None

    def __enter__(self):
        from .safety_ui import native_safety_host, warning_monitor_info
        from .input_log import configure_from_environment, note
        configure_from_environment()
        note("supervised presentation starting")
        if self._device is not None:
            try:
                warning_monitor_info(self._device)
            except RuntimeError:
                # The monitor previously used by the target has been unplugged.
                self._device = None
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.owner = self
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": .1},
                                        name="input-session-presentation", daemon=True)
        self._thread.start()
        try:
            self._host = native_safety_host(self, monitor_device=self._device, session_view=self._view)
            self._host.start()
            self._host.assert_dispatch_ready()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        self._closing = True
        try:
            if self._host is not None:
                self._host.close()
        finally:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(2)

    @property
    def indicator_hwnd(self):
        return self._host.indicator_hwnd

    @property
    def monitor_device(self):
        return self._view()[1]

    def _view(self):
        with self._lock:
            return self._label, self._device

    def set_phase(self, label):
        with self._lock:
            self._label = str(label)

    def bind_window(self, hwnd, pid):
        """Only select the warning monitor; never select a target for input."""
        if sys.platform.startswith("linux"):
            from screph_input.input_devices.linux_desktop import window_identity, window_monitor
            identity = window_identity(hwnd)
            device = window_monitor(hwnd) if identity is not None and identity[1] == pid else None
            if device is None:
                return False
            with self._lock:
                self._device = device
            return True
        import win32api
        import win32con
        import win32gui
        import win32process
        from screph_input.input_devices.windows_coordinates import physical_coordinates
        with physical_coordinates():
            if not win32gui.IsWindow(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
                return False
            monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONULL)
            if not monitor:
                return False
            device = win32api.GetMonitorInfo(monitor)["Device"]
        with self._lock:
            self._device = device
        return True

    @contextmanager
    def child_environment(self):
        with self._lock:
            if self._owner is not None:
                raise RuntimeError("Input presentation already belongs to a child")
            self._owner = secrets.token_hex(32)
            self._generation += 1
            self._commands.clear()
            self._seq = 0
            self._state, self._dialog = {}, {}
            self._synced_pause = False
            value = json.dumps([self._server.server_address[1], self._owner])
        try:
            yield {ENVIRONMENT: value}
        finally:
            with self._lock:
                self._release_child()
                self._owner = None
            self.service_latch()

    def _release_child(self):
        if self._panic or self._state.get("state") in {"latched", "finished"}:
            self._panic = True
            self._stop_requested.set()
        if self._child_handle is not None:
            self._child_handle.Close()
        self._child_pid = self._child_handle = None
        self._generation += 1
        self._seq = 0
        self._commands.clear()
        self._state, self._dialog = {}, {}
        self._synced_pause = False

    def _observe_exit(self):
        if self._child_handle is not None and _exited(self._child_handle):
            self._release_child()

    def _command(self, kind, **details):
        self._seq += 1
        self._commands.append(dict(seq=self._seq, kind=kind, **details))

    def exchange(self, request):
        """One authenticated child supplies state and receives the outstanding native events."""
        with self._lock:
            if self._closing or self._owner is None or not hmac.compare_digest(self._owner, request["ticket"]):
                raise ValueError("Expired input session")
            pid = request["sender_pid"]
            self._observe_exit()
            if type(pid) is not int or pid <= 0 or self._child_pid not in (None, pid):
                raise ValueError("Another process owns this child presentation")
            action = request["action"]
            if action == "target":
                # Passive observers can rebind the screen between workers.
                # Only a reporting input coordinator claims the presentation.
                self.bind_window(int(request["hwnd"]), int(request["pid"]))
                return {}
            if action not in {"poll", "dispatch"}:
                raise ValueError("Unknown input presentation operation")
            fields = {field: request["status"][field] for field in _STATUS_FIELDS}
            if self._child_pid is None:
                if request["ack"] != 0:
                    raise ValueError("Stale input presentation acknowledgement")
                handle = _process_handle(pid)
                try:
                    if _exited(handle):
                        raise ValueError("Input presentation sender has exited")
                except BaseException:
                    handle.Close()
                    raise
                self._child_pid, self._child_handle = pid, handle
            before = self._state
            self._state = fields
            self._dialog = request.get("dialog") or {}
            while self._commands and self._commands[0]["seq"] <= request["ack"]:
                self._commands.popleft()
            if self._state["state"] == "ready" and before.get("state") == "latched":
                self._panic = False
            if self._panic and self._state["state"] == "ready" and not any(c["kind"] == "latch" for c in self._commands):
                self._command("latch", reason="session stopped")
            if self._state["active_clients"] and self._paused != self._synced_pause:
                self._command("toggle_pause")
                self._synced_pause = self._paused
            if action == "dispatch":
                if self._panic or self._stop_delivered:
                    raise RuntimeError("Input session stopped")
                self._host.assert_dispatch_ready()
            return {"commands": list(self._commands)}

    # Native presentation callbacks. Raw keyboard callbacks only change memory.
    def status(self):
        with self._lock:
            self._observe_exit()
            state = dict(state="ready", generation=0, phase="idle", remaining_ms=0,
                         execution_name="", release_status="", finish_status="", active_clients=0)
            state.update(self._state)
            if state["phase"] == "idle" and self._stop_delivered:
                state["phase"] = "stopped_idle"
            elif state["phase"] == "idle" and self._paused:
                state["phase"] = "manual_pause"
            state["generation"] += self._generation << 32
            return SimpleNamespace(**state)

    def latch_by_keys(self, reason):
        self.latch(reason, by_keys=True)

    def latch(self, reason, *, by_keys=False):
        with self._lock:
            if self._panic:
                return
            self._panic = True
            if self._owner and self._state.get("active_clients"):
                self._command("latch", reason=reason, by_keys=by_keys)
            else:
                self._stop_requested.set()

    def toggle_pause(self):
        with self._lock:
            if not self._panic:
                self._paused = not self._paused

    def service_latch(self):
        with self._lock:
            if not self._stop_requested.is_set() or self._closing or self._stop_delivered:
                return
            self._stop_delivered = True
            self._stop_requested.clear()
        try:
            self._stop()
        except BaseException:
            with self._lock:
                self._stop_delivered = False
                self._stop_requested.set()
            raise

    def platform_failed(self, detail):
        if not self._closing:
            self.latch(str(detail)[:200])
            self._stop_requested.set()
            self.service_latch()

    def publish_warning_visible(self, generation):
        with self._lock:
            if self.status().generation == generation and self._state.get("phase") == "preparing":
                command = ("warning", self._state["generation"])
                if not any((c["kind"], c.get("generation")) == command for c in self._commands):
                    self._command("warning", generation=command[1])

    def describe_dialog(self):
        with self._lock:
            return dict(self._dialog, generation=self.status().generation)

    def publish_dialog_visibility(self, generation, visible):
        with self._lock:
            if (self._dialog and self.status().generation == generation and
                    self._dialog.get("visible") != visible and
                    not any(c["kind"] == "dialog_visible" and c["visible"] == visible for c in self._commands)):
                self._command("dialog_visible", generation=self._state["generation"], visible=visible)

    def resolve_dialog(self, *, generation, dialog_id, button):
        with self._lock:
            if (self.status().generation != generation or self._dialog.get("dialog_id") != dialog_id or
                    button not in {"close", "continue", "finish"}):
                raise ValueError("Stale input session dialog")
            self._command("resolve", generation=self._state["generation"], dialog_id=dialog_id, button=button)
            if button == "finish":
                self._stop_requested.set()


def _endpoint():
    value = os.environ.get(ENVIRONMENT)
    if value is None:
        return None
    port, ticket = json.loads(value)
    if not isinstance(ticket, str) or len(ticket) != 64 or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid inherited input presentation endpoint")
    return port, ticket


def _connect(port):
    connection = socket.create_connection(("127.0.0.1", port), timeout=_CONNECT_TIMEOUT_S)
    connection.settimeout(_EXCHANGE_TIMEOUT_S)
    return connection


def bind_supervised_input_window(hwnd, pid):
    """Update an inherited session when an input consumer validates a new target window."""
    endpoint = _endpoint()
    if endpoint is not None:
        port, ticket = endpoint
        with _connect(port) as connection:
            with connection.makefile("rwb") as stream:
                _send(stream, dict(ticket=ticket, sender_pid=os.getpid(), action="target", hwnd=hwnd, pid=pid))
                _receive(stream)


def child_presentation(coordinator):
    endpoint = _endpoint()
    return _ChildPresentation(coordinator, *endpoint) if endpoint else None


class _ChildPresentation:
    def __init__(self, coordinator, port, ticket):
        self.coordinator, self.port, self.ticket = coordinator, port, ticket
        self._socket = self._stream = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._ack = 0

    def start(self):
        from .input_log import configure_from_environment, note
        configure_from_environment()
        note("child presentation connecting to launcher port %s", self.port)
        self._socket = _connect(self.port)
        self._stream = self._socket.makefile("rwb")
        try:
            self._exchange("poll")
        except BaseException:
            self.close()
            raise
        self._thread = threading.Thread(target=self._poll, name="input-session-controls", daemon=True)
        self._thread.start()
        atexit.register(self.close)

    def _poll(self):
        # This thread shares the link lock and the interpreter with the thread that
        # paces input. Descheduled at normal priority while holding either, it
        # stalls a trajectory for a whole scheduler quantum; its own work is tiny.
        from screph_input.input_devices.thread_priority import input_pacing_priority
        from .input_log import note
        try:
            with input_pacing_priority():
                previous = time.perf_counter()
                while not self._stop.is_set():
                    started = time.perf_counter()
                    self._exchange("poll")
                    finished = time.perf_counter()
                    # A late poll names the side that held it: this thread (no
                    # processor, interpreter lock, link lock) or the launcher.
                    if finished - previous > _SLOW_LINK_S:
                        note("presentation poll late: %.1f s since the last one, its answer took %.1f s",
                             started - previous, finished - started, level=30)
                    previous = finished
                    self._wake.wait(.05)
                    self._wake.clear()
        except (OSError, EOFError, RuntimeError, ValueError) as error:
            note("presentation link lost in the child (stopping=%s): %s: %s", self._stop.is_set(),
                 type(error).__name__, error, level=40)
            if not self._stop.is_set():
                self.coordinator.platform_failed(str(error))
                self.coordinator.service_latch()

    def _exchange(self, action):
        with self._lock:
            status = self.coordinator.status()
            fields = {name: getattr(status, name) for name in _STATUS_FIELDS}
            dialog = self.coordinator.describe_dialog() if status.state in {"latched", "finished"} else None
            _send(self._stream, dict(ticket=self.ticket, sender_pid=os.getpid(), action=action,
                                     status=fields, dialog=dialog, ack=self._ack))
            for command in _receive(self._stream)["commands"]:
                if command["seq"] <= self._ack:
                    continue
                self._ack = command["seq"]
                kind = command["kind"]
                if kind == "warning":
                    self.coordinator.publish_warning_visible(command["generation"])
                elif kind == "latch":
                    from .input_log import note
                    note("launcher ordered a latch: %s", command["reason"], level=40)
                    latch = self.coordinator.latch_by_keys if command.get("by_keys") else self.coordinator.latch
                    latch(command["reason"])
                    self.coordinator.service_latch()
                elif kind == "toggle_pause":
                    self.coordinator.toggle_pause()
                elif kind == "dialog_visible":
                    self.coordinator.publish_dialog_visibility(command["generation"], command["visible"])
                elif kind == "resolve":
                    self.coordinator.resolve_dialog(generation=command["generation"], dialog_id=command["dialog_id"],
                                                    button=command["button"])

    def request_warning(self, generation):
        self._wake.set()

    def assert_dispatch_ready(self):
        self._exchange("dispatch")

    def close(self):
        self._stop.set()
        self._wake.set()
        thread = getattr(self, "_thread", None)
        if thread and thread is not threading.current_thread():
            thread.join(3)
        if self._stream:
            self._stream.close()
        if self._socket:
            self._socket.close()
