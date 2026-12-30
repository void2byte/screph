"""Direct calls on one assigned resource. The application owns the loop and all postconditions."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, replace
from math import isfinite
from threading import Lock, RLock
from time import monotonic
from typing import Literal
from uuid import uuid4

from runtime.host_capture.protocol import CaptureError, number, token
from runtime.program.commands import Command, Decision
from runtime.program.frames import FrameInvalidated, FrameView
from runtime.program.history import HistoryError, RunHistory
from runtime.sources import SourceGap

from . import window_route
from .drag import DRAG
from .liveness import PAUSE_REASONS, StopReport
from .protocol import (
    Refused, claim, hex_string, intent, invoke, receipt_evidence, request_message, require, window_instance,
)
from .session import supervising
from .window_actions import (
    CLICK, CTRL_CLICK, DOUBLE_CLICK, FOCUS, HOTKEY, KEY, LIBRARY_INPUT, MOVE, RIGHT_CLICK, SCROLL, TEXT,
    LIBRARY_OPTIONS, WindowAction, avoid_fields, check_ticks,
)
from .window_resource import WindowResource, valid_executable
from .window_service import WindowConnectError as WindowConnectError


@dataclass(frozen=True, slots=True)
class AvailableWindow:
    """Private, live selection data. Discovery never opens capture or an actuator."""

    title: str = field(repr=False)
    native_id: int = field(repr=False)
    pid: int = field(repr=False)
    created_at: int = field(repr=False)
    window_class: str = field(repr=False)
    foreground: bool
    resource: WindowResource


def find_windows(route, *, executable: str, slot="assigned-window") -> tuple[AvailableWindow, ...]:
    """Look up owner-visible windows of one executable. The caller chooses among the results."""
    require(valid_executable(executable), "window.invalid_executable")
    require(token(slot), "window.invalid_slot")
    with closing(route.channel("control")) as channel:
        rows = invoke(channel, "window.find", node=route.profile, slot=slot, executable=executable)
    require(type(rows) is list, "window.invalid_catalog")
    result, handles = [], set()
    for row in rows:
        require(type(row) is dict and set(row) == {"title", "native_id", "pid", "created_at", "window_class",
                                                   "foreground", "resource"}
                and type(row["title"]) is str and type(row["window_class"]) is str
                and type(row["foreground"]) is bool and number(row["pid"], 1, 2**32 - 1)
                and number(row["native_id"], 1, 2**64 - 1) and number(row["created_at"], 1)
                and row["native_id"] not in handles, "window.invalid_catalog")
        handles.add(row["native_id"])
        ref = row["resource"]
        require(type(ref) is dict and type(ref.get("operations")) is list, "window.invalid_catalog")
        try:
            resource = WindowResource(**dict(ref, operations=tuple(ref["operations"])))
        except (ValueError, TypeError):
            raise Refused("window.invalid_catalog") from None
        expected = window_instance(route.profile, slot, row["pid"], row["created_at"])
        require((resource.node, resource.slot, resource.instance_id) == (route.profile, slot, expected),
                "window.assignment_changed")
        result.append(AvailableWindow(**dict(row, resource=resource)))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class WindowInfo:
    instance_id: str
    pid: int = field(repr=False)
    native_id: int = field(repr=False)
    title: str = field(repr=False)
    client_rect: tuple[int, int, int, int]
    width: int
    height: int
    work_area: tuple[int, int, int, int] | None
    foreground: bool
    reference: str


@dataclass(frozen=True, slots=True)
class Control:
    paused: bool
    stopped: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class InputState:
    """A momentary observation, never an input grant or a command outcome."""
    operator_active: bool
    foreground: bool


@dataclass(frozen=True, slots=True)
class Receipt:
    """A device result. There is deliberately no field for the application's interpretation."""

    command_id: str
    status: Literal["completed", "rejected", "unknown", "interrupted"]
    boundary_ns: int | None
    release: str
    code: str


@dataclass(frozen=True, slots=True)
class ReceiptRecord:
    receipt: Receipt
    settled: bool
    stop_report: StopReport | None


@contextmanager
def input_probe(route, resource: WindowResource, *, access="input"):
    """Sample one assigned desktop on a single passive control channel between leases."""
    endpoint = resource.select(access)
    require(route.profile == endpoint.node and route.resource == endpoint.resource and endpoint.operations,
            "window.input_required")

    def read_state() -> InputState:
        require(active, "window.probe_closed")
        row = invoke(channel, "window.input_state", node=endpoint.node, release=endpoint.release)
        require(type(row) is dict and set(row) == {"release", "instance_id", "operator_active", "foreground"}
                and (row["release"], row["instance_id"]) == (endpoint.release, endpoint.instance_id)
                and type(row["operator_active"]) is bool and type(row["foreground"]) is bool,
                "window.invalid_input_state")
        return InputState(row["operator_active"], row["foreground"])

    with closing(route.channel("control")) as channel:
        active = True
        try:
            yield read_state
        finally:
            active = False


def read_input_state(route, resource: WindowResource, *, access="input") -> InputState:
    """Take a single sample without opening the driver or claiming input."""
    with input_probe(route, resource, access=access) as read_state:
        return read_state()


def read_receipt(route, resource: WindowResource, *, grant, command_id, access="input") -> ReceiptRecord:
    """Query an earlier grant on its original peer, without starting capture or a new executor."""
    endpoint = resource.select(access)
    require(route.profile == endpoint.node and route.resource == endpoint.resource and endpoint.operations
            and hex_string(command_id, 32) and hex_string(grant), "window.invalid_receipt")
    with closing(route.channel("control")) as channel:
        row = invoke(channel, "window.receipt", node=endpoint.node, release=endpoint.release,
                     grant=grant, command_id=command_id)
    require(type(row) is dict and set(row) == {"receipt", "grant", "release", "settled", "stop_report"}
            and (row["grant"], row["release"]) == (grant, endpoint.release)
            and type(row["settled"]) is bool, "window.invalid_receipt")
    status, evidence = receipt_evidence(row["receipt"], command_id)
    stop = StopReport.read(row["stop_report"], grant) if row["stop_report"] is not None else None
    result = Receipt(command_id, status, evidence.boundary_ns, evidence.release, evidence.code)
    return ReceiptRecord(result, row["settled"], stop)


class Frame(FrameView):
    __slots__ = ()

    @property
    def reference(self):
        return self.frame_ref.source_id.removeprefix("capture.")

    @property
    def frame_id(self):
        return self.frame_ref.frame_id


def _rect(value):
    require(type(value) is list and len(value) == 4 and all(number(i, -(2**31), 2**31 - 1) for i in value)
            and min(value[2:]) > 0, "window.invalid_geometry")
    return tuple(value)


def _click(button, clicks, modifiers):
    require(type(clicks) is int and type(modifiers) in (tuple, list)
            and all(type(m) is str for m in modifiers), "window.invalid_click")
    variant = (button, clicks, tuple(m.upper() for m in modifiers))
    actions = {("left", 1, ()): CLICK, ("left", 2, ()): DOUBLE_CLICK,
               ("right", 1, ()): RIGHT_CLICK, ("left", 1, ("CTRL",)): CTRL_CLICK}
    require(type(button) is str and variant in actions, "window.invalid_click")
    return actions[variant]


class _OverlaySender:
    """At most MAX_RATE overlay.draw exchanges a second, each with at most MAX_BATCH events."""

    MAX_QUEUE, MAX_BATCH, MAX_RATE = 512, 64, 10

    def __init__(self, port):
        from collections import deque
        from threading import Event, Thread

        self._port = port
        self._pending = deque(maxlen=self.MAX_QUEUE)  # The oldest labels are dropped first.
        self._wake, self._closed = Event(), Event()
        self._thread = Thread(target=self._run, name="window-overlay", daemon=True)
        self._thread.start()

    def push(self, events):
        if isinstance(events, dict):
            events = [events]
        self._pending.extend(event for event in events if isinstance(event, dict))
        self._wake.set()

    def close(self):
        self._closed.set()
        self._wake.set()

    def _run(self):
        port = self._port
        while not self._closed.is_set():
            self._wake.wait()
            self._wake.clear()
            while self._pending and not self._closed.is_set():
                # Input owns the serial lane. Never wait behind it and never delay it.
                if not port._lock.acquire(blocking=False):
                    self._closed.wait(.02)
                    continue
                # Labels also yield to a frame, as nodes before 24.12.2026 refuse either beside the other.
                if not port._capture_lock.acquire(blocking=False):
                    port._lock.release()
                    self._closed.wait(.02)
                    continue
                try:
                    batch = [self._pending.popleft() for _ in range(min(len(self._pending), self.MAX_BATCH))]
                    if port.control().stopped:
                        self._pending.clear()
                        return
                    port._executor.command("overlay.draw", events=batch, timeout=2)
                except Exception:
                    pass  # A lost overlay batch is not sent again.
                finally:
                    port._capture_lock.release()
                    port._lock.release()
                self._closed.wait(1 / self.MAX_RATE)


def _current_motion():
    """The caller's straightened_motion() profile, or None for the library default."""
    from screph_input.input_devices.motion import current_motion
    return current_motion()


def _motion_field():
    # Only a non-default profile is sent, so a call outside straightened_motion() is unchanged.
    motion = _current_motion()
    return {} if motion is None else {"motion": motion}


def _plain(value):
    """Tuples become lists so that the host check and the node see the same JSON value."""
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _key(value):
    require(type(value) is str and value.isascii(), "window.invalid_key")
    name = value.upper()
    return "ESC" if name == "ESCAPE" else name


class WindowPort:
    """Serial input over the existing three lanes. Frames and control stay available during a call."""

    def __init__(self, link, endpoint, history, stopped):
        self._link = link
        self._executor = link.executor
        self._binding = link.binding
        self._endpoint = endpoint
        self._history = history
        self._stopped = stopped
        self._lock = RLock()
        self._capture_lock = Lock()
        self._overlay = None
        self._commands = {}
        self.session_id = link.session_id
        self.spec = link.spec
        self.grant = self._executor.grant.identity
        self.input_warning_ms = self._executor.input_warning_ms
        history.claim_session(self.session_id)
        self._event(self.session_id, "open", status="opened", lease_run=link.run_id, grant=self.grant,
                    release=endpoint.release, instance_id=endpoint.instance_id, reference=link.binding.digest,
                    operations=endpoint.operations, input_warning_ms=self.input_warning_ms)

    def _event(self, step, phase, **data):
        try:
            self._history.append(step, self.session_id, phase, **data)
        except BaseException:
            self.request_stop()
            raise

    def request_stop(self):
        self._link.request_stop("requested")

    @property
    def stop_report(self):
        return self._executor.stop_report

    @property
    def cleanup_complete(self):
        return self._link.cleanup_complete and self._executor.revoked

    def control(self) -> Control:
        if self._stopped():
            self.request_stop()
            return Control(False, True, "execution.stopped")
        reason = self.stop_report.reason if self.stop_report else self._executor.link_failure
        if self._executor.wait_stopped(0):
            # The terminal reason can describe a takeover. A closed lease is
            # never resumable. Preserve the reason for the next binding.
            return Control(False, True, reason or "execution.stopped")
        reason = reason or self._executor.pause_reason
        return Control(reason in PAUSE_REASONS, False, reason)

    def resume(self) -> Control:
        """Sample the owner again after takeover. Never focus, dispatch or replay an action."""
        with self._lock:
            current = self.control()
            if current.stopped:
                return current
            try:
                self._executor.resume()
            except Refused:
                if not self._executor.wait_stopped(0):
                    raise
            return self.control()

    def _check(self):
        current = self.control()
        if current.stopped or current.paused:
            raise Refused(current.reason)

    def clock_ns(self) -> int:
        self._check()
        return self._executor.clock_ns()

    def info(self) -> WindowInfo:
        with self._lock:
            self._check()
            data = self._executor.command("window.info", timeout=5)
            self._check()
            require(isinstance(data, dict) and set(data) == set(WindowInfo.__dataclass_fields__)
                    and data["instance_id"] == self._endpoint.instance_id
                    and data["reference"] == self._binding.digest
                    and number(data["pid"], 1, 2**32 - 1) and isinstance(data["title"], str)
                    and number(data["native_id"], 1, 2**64 - 1)
                    and type(data["foreground"]) is bool
                    and data["width"] == self._binding.width and data["height"] == self._binding.height,
                    "window.invalid_metadata")
            data["client_rect"] = _rect(data["client_rect"])
            if data["work_area"] is not None:
                data["work_area"] = _rect(data["work_area"])
            return WindowInfo(**data)

    def keyboard_layout(self) -> int:
        """Read the foreground HKL on the owner. Never switch a user's layout."""
        with self._lock:
            self._check()
            require(TEXT in self._endpoint.operations, "window.layout_denied")
            hkl = self._executor.command("window.layout", timeout=5)
            self._check()
            require(number(hkl, 1, 2**64 - 1), "window.invalid_layout")
            return hkl

    def overlay(self, events) -> None:
        """overlay.draw: recognition labels over the window on the node, in frame coordinates.

        Never waits and never retries. A background sender coalesces events, yields to every input
        call (it only takes the port lock when free) and drops what does not fit or fails.
        """
        if self._overlay is None:
            self._overlay = _OverlaySender(self)
        self._overlay.push(events)

    def read(self, function: str, *args):
        """library.read: one listed read-only query on the owner, on the serial lane. No input grant."""
        with self._lock:
            self._check()
            require(type(function) is str, "window.read_denied")
            data = self._executor.command("library.read", function=function, args=list(args), timeout=5)
            self._check()
            return data

    def call(self, method: str, *args, frame: Frame, **kwargs) -> Receipt:
        """library.input: one input library call with the same guard, journal and receipt as click_area.

        Areas are frame pixels. ``motion`` (straightened_motion arguments) defaults to the
        caller's current profile. Requires ``library.input`` in the assigned operations.
        """
        if "motion" not in kwargs:
            if type(method) is str and method in LIBRARY_OPTIONS:
                kwargs.update(_motion_field())
        elif kwargs["motion"] is None:
            del kwargs["motion"]
        return self._send(LIBRARY_INPUT, frame, method=method, args=_plain(list(args)), kwargs=_plain(kwargs))

    def get_cursor_position(self) -> tuple[int, int]:
        with self._lock:
            self._check()
            require(self._endpoint.access == "input", "window.pointer_denied")
            xy = self._executor.command("window.pointer", timeout=5)
            self._check()
            require(type(xy) is list and len(xy) == 2 and all(number(v, -(2**32), 2**32) for v in xy),
                    "window.invalid_pointer")
            return tuple(xy)

    def capture(self, *, after_ns=None, timeout=15) -> Frame:
        """Read the next packet. Only the application can set a lower time boundary.

        Another thread may read while an input call is in progress. The moving pointer can then hover
        over, cover or change interface elements, so such a frame may be invalid for recognition.
        For a settled view, read with ``after_ns=receipt.boundary_ns`` after the call.
        """
        require(after_ns is None or number(after_ns), "window.invalid_boundary")
        require(type(timeout) in (int, float) and timeout > 0 and isfinite(timeout), "window.invalid_timeout")
        with self._capture_lock:
            self._check()
            deadline = monotonic() + timeout
            while (remaining := deadline - monotonic()) > 0:
                # The transport bounds one exchange, not the caller's total wait.
                packet = self._link.read_next(min(remaining, 120))
                self._check()
                if packet is None:
                    if remaining > 120:
                        continue
                    break
                if isinstance(packet, SourceGap):
                    raise CaptureError("capture.source_gap")
                try:
                    frame = Frame(packet)
                    require(frame.reference == self._binding.digest and frame.frame_ref.session_id == self.session_id,
                            "window.frame_changed")
                    if after_ns is not None and frame.captured_at_ns <= after_ns:
                        continue
                    step = uuid4().hex
                    self._event(step, "observation", status="observed", frame=frame.evidence(),
                                frame_id=frame.frame_id, checking=False, command_id="")
                    self._check()
                    frame.check_pixels()
                    return frame
                except FrameInvalidated as error:
                    self.request_stop()
                    raise CaptureError("capture.frame_invalidated") from error
            raise CaptureError("capture.no_frame")

    def _record(self, step, result, phase):
        evidence = result.evidence
        receipt = Receipt(result.command_id, result.status, evidence.boundary_ns, evidence.release, evidence.code)
        self._event(step, phase, command_id=result.command_id, status=result.status,
                    execution=asdict(evidence), confirmation_required=False)
        return receipt

    def receipt(self, command_id: str) -> Receipt:
        """Read the owner's result for an existing ID. Never submit the intent again."""
        with self._lock:
            require(hex_string(command_id, 32) and command_id in self._commands, "execution.unknown_command")
            result = self._executor.status(command_id)
            return self._record(self._commands[command_id], result, "reconcile")

    def _check_input_pixels(self, frame):
        if not frame.packet.pixels_valid:
            self.request_stop()
            raise Refused("execution.frame_invalidated")

    def _send(self, action, frame, **args) -> Receipt:
        with self._lock:
            self._check()
            require(action in self._endpoint.operations, "window.operation_denied")
            require(isinstance(frame, Frame) and frame.reference == self._binding.digest
                    and frame.frame_ref.session_id == self.session_id, "execution.frame_changed")
            request = WindowAction.parse(action, args, self._binding)
            if request.action == MOVE:
                options = args["kwargs"] if action == LIBRARY_INPUT else args
                options.pop("avoid", None)
                options.update(avoid_fields(request.avoid))
            step = uuid4().hex
            self._check_input_pixels(frame)
            issued = claim(frame.frame_ref, frame.packet.pixel_checksum, None)
            decision = Decision("application.request", action, dict(element=self._endpoint.slot, **args))
            cid = uuid4().hex
            command = Command(self._link.run_id, step, cid, self._executor.describe(), frame.frame_ref, decision)
            payload = intent(command, issued)
            if action in (TEXT, LIBRARY_INPUT) or request.avoid:
                # The variable-size arguments. Verify the actual envelope before recording a send.
                request_message(cid, "submit", grant=self.grant, intent=payload)
            self._event(step, "intent", command_id=cid, operation=action, frame_id=frame.frame_id,
                        grant=self.grant)
            try:
                self._check()
                # A pause during the durable intent can outlive a borrowed frame.
                self._check_input_pixels(frame)
            except Refused as error:
                self._event(step, "decision", command_id="", status="blocked", reason=error.code,
                            frame_id=frame.frame_id, confirmation_required=False)
                raise
            self._commands[cid] = step
            try:
                result = self._executor.submit_intent(payload, timeout=45)
            except Exception:
                # A missing reply is never a reason to resend the intent.
                self._event(step, "receipt", command_id=cid, status="unknown", reason="execution.reply_unavailable")
                return Receipt(cid, "unknown", None, "unknown", "execution.reply_unavailable")
            return self._record(step, result, "receipt")

    def focus(self, *, frame: Frame) -> Receipt:
        return self._send(FOCUS, frame)

    def click_area(self, area, *, frame: Frame, button="left", modifiers=(), clicks=1, move=True) -> Receipt:
        require(type(move) is bool, "window.invalid_stationary_point")
        args = {} if move else {"move": False}
        return self._send(_click(button, clicks, modifiers), frame, area=list(area), **args, **_motion_field())

    def move_to_area(self, area, *, frame: Frame, avoid=None) -> Receipt:
        return self._send(MOVE, frame, area=list(area), avoid=avoid, **_motion_field())

    def scroll(self, ticks, *, frame: Frame, area=None) -> Receipt:
        check_ticks(ticks)
        with self._lock:
            if area is None:
                area = (*self.get_cursor_position(), 1, 1)
            return self._send(SCROLL, frame, area=list(area), ticks=ticks, **_motion_field())

    def drag_from_to(self, start, end, *, duration, frame: Frame) -> Receipt:
        """Duration is the motion time in seconds. The input library owns the hold and release pauses."""
        require(type(duration) in (float, int) and isfinite(duration) and duration >= 0, "window.invalid_drag_duration")
        return self._send(DRAG, frame, start=list(start), end=list(end), duration_ms=round(duration * 1000),
                          **_motion_field())

    def press_key(self, key, *, frame: Frame) -> Receipt:
        return self._send(KEY, frame, key=_key(key))

    def press_hotkey(self, *keys, frame: Frame) -> Receipt:
        require(2 <= len(keys) <= 4, "window.invalid_key")
        return self._send(HOTKEY, frame, key=_key(keys[-1]), modifiers=[_key(k) for k in keys[:-1]])

    def type_text(self, text, *, frame: Frame, layout=None) -> Receipt:
        """One non-secret line. Optional expected HKL must match the bound window."""
        return self._send(TEXT, frame, text=text, layout=layout)

    def close(self):
        if self._overlay is not None:
            self._overlay.close()
        self._link.close()


@contextmanager
def open_window(route, resource: WindowResource, *, history: RunHistory, stopped, access="input",
                input_warning_timer=None, input_warning_ms=None):
    """Bind technical I/O only. Every opening owns its grant even within the same application run."""
    require(type(resource) is WindowResource and isinstance(history, RunHistory) and callable(stopped),
            "window.invalid_open")
    if history.closed:
        raise HistoryError("history.writer_stopped")
    endpoint = resource.select(access)
    if access == "observe" and route.resource is not None:
        route = replace(route, resource=None)
    if input_warning_timer is not None or input_warning_ms is not None:
        require(access == "input", "window.input_required")
        route = window_route.with_input_warning(route, input_warning_timer=input_warning_timer,
                                                input_warning_ms=input_warning_ms)

    def stop_requested():
        try:
            return stopped() is not False
        except Exception:
            return True

    require(not stop_requested(), "execution.stopped")
    port = None
    try:
        presentation_run = history.run_id if endpoint.access in ("input", "focus") else None
        with window_route.open_window(route, uuid4().hex, endpoint,
                                    presentation_run=presentation_run) as link, supervising(link, stop_requested):
            port = WindowPort(link, endpoint, history, stop_requested)
            yield port
    except BaseException:
        if history.closed:
            # Preserve the original failed intent or receipt instead of attempting another write.
            port = None
        raise
    finally:
        if port is not None:
            report = port.stop_report
            port._event(port.session_id, "close", status="closed" if port.cleanup_complete else "unknown",
                        grant=port.grant, cleanup_complete=port.cleanup_complete,
                        stop_report=asdict(report) if report else None)
