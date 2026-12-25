"""Blocking, bounded window calls through one retained, contained private worker.

Consumers schedule this API off the GUI thread. This module imports no
concrete platform worker or native connection.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
import hashlib
import json
import logging
import math
import re
from pathlib import Path
import struct
import sys
import threading
import time
import uuid

from screph_process.pipe_transport import BoundedProcessTransport, exception_details

from .live_protocol import decode_message
from .shared_frame import SharedFrameError, SharedFrameReader, validate_shared_descriptor
from .window_worker_protocol import (
    MAX_COUNTER, MAX_FRAME_WAIT_MS, MAX_WINDOW_COMMAND_BYTES, MAX_WINDOW_FRAME_BYTES,
    MAX_WINDOW_HEADER_BYTES, MAX_WINDOW_PIPE_BYTES, MAX_WINDOW_ROWS,
    WindowWorkerProtocol,
)
from .window_target import WindowReference
from .contracts import (CaptureBackendError, CaptureBackendUnavailableError,
                        CaptureFramePendingError, CaptureTargetUnavailableError, FramePacket, PixelFormat)
from .window_contracts import WindowFrame, WindowInfo, validate_frame_boundary

_POLL_SECONDS = .01
logger = logging.getLogger(__name__)
_BASE_HEADER = {"kind", "op", "request_id", "generation", "pixel_bytes"}
_HEADER_VALUE = {"reply": "result", "row": "window", "frame": "frame", "error": "code",
                 "shared_frame": "frame"}
_FRAME_KINDS = {"frame", "shared_frame"}


class WindowProcessProviderError(CaptureBackendError):
    terminal = True

    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass
class _CallContext:
    generation: str


def _request_error(protocol, code, *, terminal=False):
    if code in protocol.pending_codes:
        error = CaptureFramePendingError(code)
    elif code in protocol.target_codes:
        error = CaptureTargetUnavailableError(code)
    elif code in protocol.backend_request_codes | protocol.backend_terminal_codes:
        error = CaptureBackendUnavailableError(code)
    else:
        return WindowProcessProviderError(code)
    error.code = code
    error.terminal = terminal or code in protocol.backend_terminal_codes
    return error


def library_root() -> Path:
    """Directory that holds the ``screph_capture`` package: the worker's import root."""
    return Path(__file__).resolve().parents[1]


def worker_command(protocol: WindowWorkerProtocol):
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [sys.executable, protocol.entry_flag]
    return [sys.executable, "-u", "-m", protocol.worker_module]


def _deadline(timeout):
    if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout < 0:
        raise ValueError("Window operation timeout must be finite and nonnegative")
    return time.monotonic() + timeout


def frame_wait_ms(frame_wait, timeout) -> int:
    """Whole milliseconds a capture may wait in the worker: at most half of its timeout."""
    if (type(frame_wait) not in {int, float} or not math.isfinite(frame_wait)
            or not 0 <= frame_wait <= MAX_FRAME_WAIT_MS / 1000):
        raise ValueError("Window frame wait must be finite and at most one second")
    if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout < 0:
        raise ValueError("Window operation timeout must be finite and nonnegative")
    return int(min(frame_wait, timeout / 2) * 1000)


class WindowProcessProvider:
    """One state owner; failed transports cannot disappear during replacement."""

    def __init__(self, protocol: WindowWorkerProtocol, *, transport_factory=None, command_factory=None,
                 output_format: PixelFormat = "bgra8"):
        if output_format not in ("bgra8", "bgr8") or (output_format == "bgr8" and not protocol.shared_frames):
            raise ValueError("Unsupported window output format")
        self._output_format = output_format
        self._protocol = protocol
        self.error_codes = protocol.provider_error_codes
        self._atomic_owner_factory = None
        self._default_transport = transport_factory is None
        if self._default_transport and protocol.provider == "win32":
            from screph_process.pipe_transport_windows_atomic import WindowsAtomicPipeProcessOwner
            self._atomic_owner_factory = WindowsAtomicPipeProcessOwner
        self._transport_factory = transport_factory or BoundedProcessTransport
        self._command_factory = command_factory or (lambda: worker_command(protocol))
        self._call_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._shutdown = threading.Event()
        self._transport = None
        self._cleanup = None
        self._phase = "new"
        self._generation = uuid.uuid4().hex
        self._authority = None
        self._error = ""
        self._request_id = 0
        self._startup_failure = None
        # Only the serialized call owner reads/changes the parse buffer.
        self._buffer = bytearray()
        # Mapping of the worker's shared pixel block (protocols with shared_frames).
        self._frames = SharedFrameReader()

    @property
    def authority(self) -> str | None:
        with self._state_lock:
            return self._authority

    def snapshot(self):
        with self._state_lock:
            transport, cleanup = self._transport, self._cleanup
            result = {"phase": self._phase, "generation": self._generation,
                      "authority": self._authority, "error": self._error,
                      "transport_retained": transport is not None,
                      "startup_failure": self._startup_failure}
        try:
            state = transport.snapshot() if transport is not None else None
        except Exception:
            state = {"error": self._protocol.code("transport_failed"), "cleanup": None}
        return {**result, "transport": state,
                "cleanup": state.get("cleanup") if state is not None else cleanup}

    def _invalidate(self, generation, code):
        with self._state_lock:
            if generation != self._generation:
                return  # A timed-out waiter has no authority over a newer epoch.
            if self._phase not in {"failed", "closed"}:
                self._phase = "failed"
                self._error = code
            self._authority = None
            transport = self._transport
        if transport is not None:
            try:
                transport.kill()
            except Exception:
                with self._state_lock:
                    self._error = self._error or self._protocol.code("cleanup_incomplete")

    def _checkpoint(self, deadline, cancelled, generation):
        if cancelled is not None:
            try:
                stopped = cancelled()
            except Exception as exc:
                raise WindowProcessProviderError(self._protocol.code("cancelled")) from exc
            if stopped:
                raise WindowProcessProviderError(self._protocol.code("cancelled"))
        if time.monotonic() >= deadline:
            raise WindowProcessProviderError(self._protocol.code("timeout"))
        with self._state_lock:
            if self._shutdown.is_set():
                raise WindowProcessProviderError(self._protocol.code("closed"))
            if self._generation != generation:
                raise WindowProcessProviderError(self._protocol.code("epoch_changed"))

    def _pause(self, deadline, cancelled, generation):
        self._checkpoint(deadline, cancelled, generation)
        self._shutdown.wait(min(_POLL_SECONDS, max(0, deadline - time.monotonic())))

    def _await_output(self, transport, deadline, cancelled, generation):
        """Wait for the worker's next bytes; the slice only bounds the cancellation check."""
        self._checkpoint(deadline, cancelled, generation)
        transport.wait_output(min(_POLL_SECONDS, max(0, deadline - time.monotonic())))

    def _state(self, transport):
        try:
            state = transport.snapshot()
            if type(state) is not dict:
                raise ValueError()
            return state
        except Exception as exc:
            raise WindowProcessProviderError(self._protocol.code("transport_failed")) from exc

    def _publication_checkpoint(self, deadline, cancelled, generation, transport):
        """A buffered reply has no authority after an observed transport loss."""
        self._checkpoint(deadline, cancelled, generation)
        with self._state_lock:
            self._checkpoint(deadline, cancelled, generation)
            if self._transport is not transport or self._phase not in {"starting", "active"}:
                raise WindowProcessProviderError(self._protocol.code("reopen_required"))
            state = self._state(transport)
            if (state.get("contained") is not True or state.get("running") is not True
                    or state.get("error") or state.get("exit_code") is not None
                    or state.get("cleanup") is not None):
                raise WindowProcessProviderError(self._protocol.code("transport_failed"))
            self._checkpoint(deadline, cancelled, generation)

    def _ensure_open(self, deadline, cancelled, context, *, explicit):
        generation = context.generation
        with self._state_lock:
            if self._phase == "active":
                self._publication_checkpoint(deadline, cancelled, generation, self._transport)
                return generation, self._transport
            if self._phase == "failed":
                if not explicit:
                    raise WindowProcessProviderError(self._protocol.code("reopen_required"))
                if self._transport is not None:
                    state = self._state(self._transport)
                    cleanup = state.get("cleanup")
                    if (type(cleanup) is not dict or cleanup.get("complete") is not True
                            or state.get("thread_alive") is not False):
                        raise WindowProcessProviderError(self._protocol.code("cleanup_incomplete"))
                    self._cleanup = cleanup
                self._transport = None
                self._generation = generation = uuid.uuid4().hex
                # The owning call receives the epoch before any launch/ACK can
                # fail. A waiter still keeps its original, unrelated epoch.
                context.generation = generation
                self._request_id = 0
                self._error = ""
                self._startup_failure = None
            if self._phase not in {"new", "failed"}:
                raise WindowProcessProviderError(self._protocol.code("reopen_required"))
            self._checkpoint(deadline, cancelled, generation)
            self._buffer.clear()
            self._frames.close()
            try:
                options = {}
                if self._atomic_owner_factory is not None:
                    options["max_stderr_bytes"] = 8192
                if self._atomic_owner_factory is not None:
                    options["process_owner_factory"] = partial(
                        self._atomic_owner_factory, start_deadline=deadline)
                transport = self._transport_factory(
                    self._command_factory(), max_command_bytes=MAX_WINDOW_COMMAND_BYTES,
                    max_stdout_bytes=MAX_WINDOW_PIPE_BYTES,
                    cwd=str(library_root()), **options)
                # Publication precedes native launch, including start failures.
                self._transport = transport
                self._phase = "starting"
                transport.start()
            except Exception as exc:
                self._record_start_failure(deadline, exception=exc)
                raise WindowProcessProviderError(self._protocol.code("transport_start_failed")) from exc
        while True:
            self._checkpoint(deadline, cancelled, generation)
            state = self._state(transport)
            if state.get("contained") is True and state.get("running") is True:
                break
            if (state.get("error") or state.get("exit_code") is not None
                    or state.get("cleanup") is not None):
                self._record_start_failure(deadline, state=state)
                raise WindowProcessProviderError(self._protocol.code("transport_start_failed"))
            self._pause(deadline, cancelled, generation)
        result = self._request("open", {}, deadline, cancelled, generation, transport)
        if type(result) is not dict or set(result) != {"authority"}:
            raise self._protocol.failure()
        authority = self._protocol.identity(result["authority"])
        with self._state_lock:
            self._checkpoint(deadline, cancelled, generation)
            if self._phase != "starting":
                raise WindowProcessProviderError(self._protocol.code("reopen_required"))
            self._authority, self._phase = authority, "active"
        return generation, transport

    def _record_start_failure(self, deadline, *, exception=None, state=None):
        """Retain launch evidence before cleanup; never log command/env/stderr text."""
        try:
            transport = self._transport
            state = state if state is not None else (self._state(transport) if transport is not None else {})
            diagnostic = {"provider": self._protocol.provider, "stage": "transport_start",
                "remaining_s": round(max(0.0, deadline-time.monotonic()), 3),
                "exception": exception_details(exception),
                "transport": {key: state.get(key) for key in (
                    "pid", "running", "contained", "error", "error_details", "exit_code",
                    "thread_alive", "launch_diagnostic", "cleanup")}}
            stderr = transport.stderr_text() if transport is not None and hasattr(transport, "stderr_text") else ""
            if stderr:
                detail = {"retained_bytes": len(stderr.encode("utf-8")),
                          "sha256": hashlib.sha256(stderr.encode("utf-8")).hexdigest()}
                match = re.search(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)):",
                                  stderr.splitlines()[-1])
                if match:
                    detail["exception_type"] = match.group(1)[:128]
                diagnostic["stderr"] = detail
            self._startup_failure = diagnostic
            logger.warning("Window provider startup failed: %s", json.dumps(diagnostic, ensure_ascii=True))
        except Exception:
            # An optional diagnostic cannot replace the launch/cleanup result.
            pass

    def _next_message(self, operation, request_id, generation):
        if len(self._buffer) < 4:
            return None
        size, = struct.unpack("!I", self._buffer[:4])
        if not 0 < size <= MAX_WINDOW_HEADER_BYTES:
            raise self._protocol.failure()
        if len(self._buffer) < 4 + size:
            return None
        header = json.loads(self._buffer[4:4 + size], object_pairs_hook=self._protocol.unique_object,
                            parse_constant=self._protocol.bad_constant)
        if type(header) is not dict:
            raise self._protocol.failure()
        kind = header.get("kind")
        if (type(kind) is not str or kind not in _HEADER_VALUE
                or set(header) != (_BASE_HEADER | {_HEADER_VALUE[kind]}
                                   | ({"shared"} if kind == "shared_frame" else set()))
                or type(header["request_id"]) is not int or header["request_id"] != request_id
                or header["generation"] != generation or header["op"] != operation):
            raise self._protocol.failure()
        count = header["pixel_bytes"]
        if (type(count) is not int or not 0 <= count <= MAX_WINDOW_FRAME_BYTES
                or (kind != "frame" and count != 0)
                or (kind == "row" and operation != "enumerate")
                or (kind in _FRAME_KINDS and operation != "capture")
                # One protocol has exactly one way to deliver its pixels.
                or (kind in _FRAME_KINDS and (kind == "shared_frame") is not self._protocol.shared_frames)
                or (kind == "reply" and operation == "capture")):
            raise self._protocol.failure()
        return decode_message(self._buffer, max_frame_bytes=MAX_WINDOW_FRAME_BYTES,
                              max_header_bytes=MAX_WINDOW_HEADER_BYTES)

    def _shared_frame(self, header, arguments):
        meta, descriptor = header["frame"], header["shared"]
        try:
            _, size = validate_shared_descriptor(descriptor)
            window = self._protocol.validate_shared_frame(meta, size)
            if (window.reference.to_dict() != arguments["reference"]
                    or meta["captured_at_ns"] <= arguments["after_ns"]):
                raise self._protocol.failure()
            # _call_lock prevents another capture until read() has released the mapped rows.
            width, height, stride = meta["width"], meta["height"], meta["stride"]
            rows = (width, height, stride) if self._output_format == "bgr8" else None
            pixels = self._frames.read(descriptor, bgr_rows=rows)
            packet = FramePacket(meta["sequence"], meta["captured_at_ns"], width, height,
                                 width * 3 if rows else stride, pixels, "window",
                                 window.reference.source_id, self._output_format)
            return WindowFrame(window, packet)
        except SharedFrameError as exc:
            raise self._protocol.failure() from exc

    def _request(self, operation, arguments, deadline, cancelled, generation, transport):
        self._checkpoint(deadline, cancelled, generation)
        unsolicited, _ = transport.drain()
        if unsolicited or self._buffer:
            raise self._protocol.failure()
        with self._state_lock:
            self._checkpoint(deadline, cancelled, generation)
            if self._phase not in {"starting", "active"}:
                raise WindowProcessProviderError(self._protocol.code("reopen_required"))
            state = self._state(transport)
            if state.get("contained") is not True or state.get("running") is not True:
                raise WindowProcessProviderError(self._protocol.code("transport_failed"))
            self._request_id += 1
            if self._request_id > MAX_COUNTER:
                raise self._protocol.failure()
            request_id = self._request_id
            packet = (json.dumps({"op": operation, "request_id": request_id,
                                  "generation": generation, **arguments},
                                 separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
            if len(packet) > MAX_WINDOW_COMMAND_BYTES:
                raise self._protocol.failure()
            # The transport send only queues bounded bytes; its owner writes them.
            transport.send(packet)
        rows, references = [], set()
        while True:
            self._checkpoint(deadline, cancelled, generation)
            with self._state_lock:
                if self._phase not in {"starting", "active"}:
                    raise WindowProcessProviderError(self._protocol.code("reopen_required"))
            data, _stderr_count = transport.drain()
            if len(self._buffer) + len(data) > MAX_WINDOW_PIPE_BYTES:
                raise self._protocol.failure()
            self._buffer.extend(data)
            while True:
                self._checkpoint(deadline, cancelled, generation)
                message = self._next_message(operation, request_id, generation)
                if message is None:
                    break
                header, pixels = message
                kind = header["kind"]
                if kind == "row":
                    window = self._window(header["window"])
                    reference = window.reference
                    if len(rows) >= MAX_WINDOW_ROWS or reference in references:
                        raise self._protocol.failure()
                    rows.append(window)
                    references.add(reference)
                    continue
                if self._buffer:
                    raise self._protocol.failure()
                self._checkpoint(deadline, cancelled, generation)
                if kind == "error":
                    code = header["code"]
                    if type(code) is not str or code not in self._protocol.error_codes:
                        raise self._protocol.failure()
                    if code in self._protocol.request_error_codes and operation not in {"open", "suspend_capture"}:
                        self._publication_checkpoint(deadline, cancelled, generation, transport)
                    raise _request_error(self._protocol, code, terminal=operation in {"open", "suspend_capture"})
                if kind in _FRAME_KINDS:
                    if kind == "shared_frame":
                        frame = self._shared_frame(header, arguments)
                    else:
                        frame = self._protocol.validate_frame(header["frame"], pixels)
                        if (frame.window.reference.to_dict() != arguments["reference"]
                                or frame.packet.captured_at_ns <= arguments["after_ns"]):
                            raise self._protocol.failure()
                    self._publication_checkpoint(deadline, cancelled, generation, transport)
                    return frame
                result = header["result"]
                if operation == "suspend_capture" and result is not None:
                    raise self._protocol.failure()
                if operation == "enumerate":
                    if (type(result) is not dict or set(result) != {"count"}
                            or type(result["count"]) is not int or result["count"] != len(rows)):
                        raise self._protocol.failure()
                    self._publication_checkpoint(deadline, cancelled, generation, transport)
                    return rows
                if operation in {"resolve", "foreground"}:
                    if result is None and operation == "foreground":
                        self._publication_checkpoint(deadline, cancelled, generation, transport)
                        return None
                    window = self._window(result)
                    if operation == "resolve" and window.reference.to_dict() != arguments["reference"]:
                        raise self._protocol.failure()
                    self._publication_checkpoint(deadline, cancelled, generation, transport)
                    return window
                self._publication_checkpoint(deadline, cancelled, generation, transport)
                return result
            state = self._state(transport)
            if (state.get("error") or state.get("exit_code") is not None
                    or state.get("cleanup") is not None
                    or state.get("contained") is not True):
                raise WindowProcessProviderError(self._protocol.code("transport_failed"))
            self._await_output(transport, deadline, cancelled, generation)

    def _window(self, value):
        window = self._protocol.validate_window(value)
        with self._state_lock:
            if window.reference.authority != self._authority:
                raise self._protocol.failure()
        return window

    def _execute(self, operation, arguments, timeout, cancelled):
        deadline = _deadline(timeout)
        with self._state_lock:
            generation = self._generation
        context = _CallContext(generation)
        acquired = False
        try:
            while not acquired:
                self._checkpoint(deadline, cancelled, generation)
                acquired = self._call_lock.acquire(blocking=False)
                if not acquired:
                    self._pause(deadline, cancelled, generation)
            self._checkpoint(deadline, cancelled, generation)
            generation, transport = self._ensure_open(
                deadline, cancelled, context, explicit=operation == "open")
            if operation == "open":
                return None
            if "reference" in arguments:
                reference = arguments["reference"]
                self._protocol.validate_reference(reference)
                with self._state_lock:
                    if reference["authority"] != self._authority:
                        raise _request_error(self._protocol, self._protocol.code("reference_invalid"))
            result = self._request(operation, arguments, deadline, cancelled, generation, transport)
            self._checkpoint(deadline, cancelled, generation)
            return result
        except (CaptureFramePendingError, CaptureTargetUnavailableError,
                CaptureBackendUnavailableError) as exc:
            if getattr(exc, "terminal", False):
                self._invalidate(context.generation, exc.code)
            raise
        except WindowProcessProviderError as exc:
            if exc.code == self._protocol.code("timeout"):
                self._log_timeout(operation, timeout, deadline, acquired)
            self._invalidate(context.generation, exc.code)
            raise
        except Exception as exc:
            self._invalidate(context.generation, self._protocol.code("protocol_failed"))
            raise WindowProcessProviderError(self._protocol.code("protocol_failed")) from exc
        finally:
            if acquired:
                self._call_lock.release()

    def _log_timeout(self, operation, timeout, deadline, acquired):
        state = self.snapshot()
        transport = state.get("transport") or {}
        phase = state["phase"]
        stage = ("call_admission" if not acquired else
                 "worker_open_ack" if phase == "starting" and transport.get("contained") else
                 "transport_start" if phase == "starting" else
                 "request_reply")
        diagnostic = {
            "operation": operation, "stage": stage, "provider_phase": phase,
            "elapsed_s": round(time.monotonic() - (deadline - timeout), 3),
            "timeout_s": timeout, "buffered_bytes": len(self._buffer),
            "transport": {key: transport.get(key) for key in
                          ("pid", "running", "contained", "error", "exit_code", "thread_alive")},
        }
        if transport.get("error_details"):
            diagnostic["transport"]["error_details"] = transport["error_details"]
        launch = transport.get("launch_diagnostic")
        if isinstance(launch, dict):
            diagnostic["transport"]["launch_diagnostic"] = {
                key: launch.get(key) for key in
                ("stage", "activation_stage", "activation_elapsed_s", "threads_examined",
                 "start_deadline", "start_timeout_s", "tree")
            }
        logger.warning("Window provider timed out: %s",
                       json.dumps(diagnostic, ensure_ascii=True))

    def open(self, *, timeout=2.5, cancelled=None) -> None:
        return self._execute("open", {}, timeout, cancelled)

    @staticmethod
    def _exclude_process(exclude_process_id):
        if (exclude_process_id is not None and (type(exclude_process_id) is not int
                or not 0 <= exclude_process_id < 2**32)):
            raise ValueError("Invalid excluded window process identifier")

    def _reference(self, reference):
        if not isinstance(reference, WindowReference) or reference.provider != self._protocol.provider:
            raise _request_error(self._protocol, self._protocol.code("reference_invalid"))
        return reference.to_dict()

    def enumerate_windows(self, exclude_process_id=None, *, timeout=2.5, cancelled=None) -> list[WindowInfo]:
        self._exclude_process(exclude_process_id)
        return self._execute("enumerate", {"exclude_process_id": exclude_process_id}, timeout, cancelled)

    def foreground_window(self, exclude_process_id=None, *, timeout=2.5, cancelled=None) -> WindowInfo | None:
        self._exclude_process(exclude_process_id)
        return self._execute("foreground", {"exclude_process_id": exclude_process_id}, timeout, cancelled)

    def resolve(self, reference: WindowReference, *, timeout=2.5, cancelled=None) -> WindowInfo:
        return self._execute("resolve", {"reference": self._reference(reference)}, timeout, cancelled)

    def capture(self, reference: WindowReference, *, cursor_capture=False, timeout=2.5,
                cancelled=None, after_ns=0, frame_wait=0.0) -> WindowFrame:
        """Capture one frame newer than ``after_ns``.

        ``frame_wait`` seconds may be spent in the worker waiting for such a
        frame before ``frame_not_newer``/``frame_pending`` is reported, which
        saves a whole request round trip per missing frame. It never exceeds
        half of ``timeout``, so the request itself cannot time out on it.
        """
        validate_frame_boundary(after_ns)
        if type(cursor_capture) is not bool:
            raise ValueError("Window cursor capture must be boolean")
        arguments = {"reference": self._reference(reference),
                     "cursor_capture": cursor_capture, "after_ns": after_ns}
        wait_ms = frame_wait_ms(frame_wait, timeout)
        if self._protocol.frame_wait:
            arguments["wait_ms"] = wait_ms
        elif wait_ms:
            raise ValueError("This window provider cannot wait for a newer frame")
        return self._execute("capture", arguments, timeout, cancelled)

    def suspend_capture(self, *, timeout=2.5, cancelled=None) -> None:
        """Release frame acquisition without replacing the worker or its claims."""
        return self._execute("suspend_capture", {}, timeout, cancelled)

    def close(self, timeout=2.5) -> bool:
        deadline = _deadline(timeout)
        with self._state_lock:
            self._shutdown.set()  # Terminal close; no newer epoch can be created.
            generation, transport = self._generation, self._transport
            self._authority = None
            self._phase = "closed"
        self._invalidate(generation, self._protocol.code("closed"))
        self._frames.close()
        if transport is None:
            return True
        while True:
            try:
                state = self._state(transport)
            except WindowProcessProviderError:
                return False
            cleanup = state.get("cleanup")
            if (type(cleanup) is dict and cleanup.get("complete") is True
                    and state.get("thread_alive") is False):
                with self._state_lock:
                    self._cleanup = cleanup
                    self._transport = None
                return True
            if (time.monotonic() >= deadline or (cleanup is not None
                    and state.get("thread_alive") is False)):
                return False
            time.sleep(min(_POLL_SECONDS, max(0, deadline - time.monotonic())))
