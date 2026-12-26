"""Bounded stdio client. Call blocking methods from an application worker.

This module has no Qt or ROS dependencies. A timeout bounds caller latency;
stop cancels pending calls and reaps only the process created by this client.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from importlib.resources import files
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
from typing import Any

from .environment import build_child_environment
from runtime.native_payload import ABI_GUARD_SOURCE, NativePayloadError, payload_files

PROTOCOL_VERSION = 1
MAX_JSON_LINE = 24 * 1024 * 1024
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_SUBSCRIPTIONS = 4
MAX_REQUESTS = 8
MAX_STDERR_BYTES = 16 * 1024
NATIVE_WORKER_NAME = "bridge_worker.cpython-312-x86_64-linux-gnu.so"
NATIVE_ABI_ERROR = "This Screph native export requires CPython 3.12"


class BridgeError(RuntimeError):
    """A stable machine code and bounded, non-sensitive diagnostic."""

    def __init__(self, code: str, message: str):
        super().__init__(message[:2048])
        self.code = code


@dataclass
class _Pending:
    ready: threading.Event = field(default_factory=threading.Event)
    response: dict[str, Any] | None = None
    error: BridgeError | None = None


def _timeout(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be a positive finite number")
    return float(value)


class RosBridgeClient:
    """One explicit ROS Python and one owned process, with newest-frame polling.

    ``worker_path`` is an internal seam for protocol tests. Normal application
    code uses the installed native payload or development source. Environment preparation applies only
    to the selected ROS child; the application environment remains unchanged.
    """

    def __init__(self, python_executable: str | os.PathLike[str], *, domain_id: int = 0,
                 worker_path: str | os.PathLike[str] | None = None):
        if type(domain_id) is not int or not 0 <= domain_id <= 232:
            raise ValueError("domain_id must be between 0 and 232")
        executable = os.fspath(python_executable)
        if not executable or not Path(executable).is_absolute():
            raise ValueError("Select an absolute ROS Python executable path")
        self.python_executable = executable
        self.domain_id = domain_id
        self._worker_path = Path(worker_path) if worker_path is not None else None
        self._lifecycle = threading.RLock()
        self._state = threading.RLock()
        self._pending: dict[int, _Pending] = {}
        self._events: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._stderr = bytearray()
        self._writes: queue.Queue[tuple[int, bytes] | None] = queue.Queue(MAX_REQUESTS)
        self._next_id = 0
        self._process: subprocess.Popen[bytes] | None = None
        self._threads: list[threading.Thread] = []
        self._source_dir: tempfile.TemporaryDirectory[str] | None = None
        self._terminal: BridgeError | None = None
        self._closing = False
        self._cancel_requested = threading.Event()

    @property
    def running(self) -> bool:
        with self._state:
            return self._process is not None and self._process.poll() is None and self._terminal is None and not self._closing

    @property
    def stderr_tail(self) -> str:
        """Bounded diagnostics for explicit inspection, never automatically logged."""
        with self._state:
            return bytes(self._stderr).decode("utf-8", errors="replace")

    def start(self, timeout: float = 15.0) -> dict[str, Any]:
        timeout = _timeout(timeout)
        with self._lifecycle:
            if self._process is not None:
                raise BridgeError("already_started", "Stop the existing bridge before starting again")
            if self._cancel_requested.is_set():
                raise BridgeError("cancelled", "ROS bridge connection was cancelled")
            native = False
            try:
                worker_path = self._worker_path
                if worker_path is None:
                    native_files = payload_files("ros-bridge")
                    if native_files is None:
                        source = files("ros_integration.bridge").joinpath("assets/worker.py.txt").read_bytes()
                    elif set(native_files) != {NATIVE_WORKER_NAME}:
                        raise NativePayloadError("ROS bridge native module inventory is incomplete")
                    self._source_dir = tempfile.TemporaryDirectory(prefix="screph-ros-bridge-")
                    root = Path(self._source_dir.name)
                    if native_files is None:
                        worker_path = root / "worker.py"
                        worker_path.write_bytes(source)
                    else:
                        native = True
                        (root / NATIVE_WORKER_NAME).write_bytes(native_files[NATIVE_WORKER_NAME])
                        worker_path = root / "launch.py"
                        worker_path.write_bytes(ABI_GUARD_SOURCE + b"from bridge_worker import main\nraise SystemExit(main())\n")
                if not worker_path.is_file():
                    raise BridgeError("worker_missing", "ROS bridge source resource is missing")
                env = build_child_environment(self.python_executable)
                env["ROS_DOMAIN_ID"] = str(self.domain_id)
                options: dict[str, Any] = {}
                if os.name == "nt":
                    options["creationflags"] = subprocess.CREATE_NO_WINDOW
                with self._state:
                    if self._cancel_requested.is_set():
                        raise BridgeError("cancelled", "ROS bridge connection was cancelled")
                    self._terminal = None
                    self._closing = False
                    self._stderr.clear()
                    self._events.clear()
                    self._writes = queue.Queue(MAX_REQUESTS)
                    self._process = subprocess.Popen(
                        [self.python_executable, "-u", str(worker_path.resolve())],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        env=env, shell=False, **options,
                    )
                    # Keep output buffered for readline/read1, but dispatch
                    # commands directly to the OS pipe. Closing buffered stdin
                    # after cancellation must not flush an unsent command.
                    self._process.stdin = self._process.stdin.detach()
                process = self._process
                self._threads = [
                    threading.Thread(target=self._read_stdout, args=(process,), name="ros-client-stdout", daemon=True),
                    threading.Thread(target=self._read_stderr, args=(process,), name="ros-client-stderr", daemon=True),
                    threading.Thread(target=self._write_stdin, args=(process, self._writes), name="ros-client-stdin", daemon=True),
                ]
                for thread in self._threads:
                    thread.start()
                result = self.request("hello", timeout=timeout)
                if not isinstance(result, dict) or type(result.get("protocol_version")) is not int or result["protocol_version"] != PROTOCOL_VERSION:
                    raise BridgeError("protocol_version", "ROS bridge protocol version is incompatible")
                if type(result.get("available")) is not bool:
                    raise BridgeError("invalid_response", "ROS bridge availability is missing")
                return result
            except BridgeError:
                self.stop(timeout=min(timeout, 1.0))
                if native and NATIVE_ABI_ERROR in self.stderr_tail:
                    raise BridgeError("native_runtime_incompatible",
                        "The selected ROS Python must be CPython 3.12 / Linux x86_64 (cpython-312-x86_64-linux-gnu).") from None
                raise
            except NativePayloadError as exc:
                self.stop(timeout=min(timeout, 1.0))
                raise BridgeError("native_payload_missing", str(exc)) from exc
            except (OSError, ValueError, ModuleNotFoundError) as exc:
                self.stop(timeout=min(timeout, 1.0))
                raise BridgeError("launch_failed", "Cannot launch the selected ROS Python (" + type(exc).__name__ + ")") from None

    def request(self, op: str, args: dict[str, Any] | None = None, *, timeout: float = 5.0) -> Any:
        timeout = _timeout(timeout)
        if not isinstance(op, str) or not 1 <= len(op) <= 64 or (args is not None and not isinstance(args, dict)):
            raise ValueError("op must be a string and args must be an object")
        deadline = time.monotonic() + timeout
        with self._state:
            if self._terminal is not None:
                raise BridgeError(self._terminal.code, str(self._terminal))
            if self._process is None or self._process.poll() is not None or self._closing:
                raise BridgeError("not_running", "ROS bridge is stopped")
            if len(self._pending) >= MAX_REQUESTS:
                raise BridgeError("busy", "ROS bridge has eight pending requests")
            self._next_id += 1
            identifier = self._next_id
            try:
                line = json.dumps({"id": identifier, "op": op, "args": args or {}}, ensure_ascii=True,
                                  allow_nan=False, separators=(",", ":")).encode("utf-8")
            except (TypeError, ValueError, RecursionError):
                raise BridgeError("invalid_argument", "Arguments must be finite JSON values") from None
            if len(line) > MAX_JSON_LINE:
                raise BridgeError("message_too_large", "Request JSON exceeds 24 MiB")
            pending = _Pending()
            self._pending[identifier] = pending
            writes = self._writes
        try:
            try:
                writes.put((identifier, line + b"\n"), timeout=max(0, deadline - time.monotonic()))
            except queue.Full:
                raise BridgeError("timeout", "ROS bridge request queue timed out") from None
            if not pending.ready.wait(max(0, deadline - time.monotonic())):
                raise BridgeError("timeout", "ROS bridge request timed out")
            if pending.error is not None:
                raise pending.error
            response = pending.response
            if response is None:
                raise BridgeError("disconnected", "ROS bridge disconnected")
            if response["ok"]:
                return response.get("result")
            error = response["error"]
            raise BridgeError(error["code"], error["message"])
        finally:
            with self._state:
                self._pending.pop(identifier, None)

    def poll_events(self) -> list[dict[str, Any]]:
        """Return at most one newest image per subscription and clear the queue."""
        with self._state:
            events = list(self._events.values())
            self._events.clear()
            return events

    def cancel_pending(self) -> None:
        """Invalidate this connection without waiting for subprocess I/O.

        Queued requests cannot begin dispatch after cancellation. An OS write
        already in progress cannot be recalled. Call stop from a cleanup worker
        to reap the process; reconnect with a new client after cancellation.
        The cancellation latch also covers a concurrently running start.
        """
        with self._state:
            self._cancel_requested.set()
            self._closing = True
            self._events.clear()
            self._fail(BridgeError("cancelled", "ROS bridge connection was cancelled"))
            while True:
                try:
                    self._writes.get_nowait()
                except queue.Empty:
                    break

    def _fail(self, error: BridgeError) -> None:
        with self._state:
            if self._terminal is None:
                self._terminal = error
            for pending in self._pending.values():
                if not pending.ready.is_set():
                    pending.error = self._terminal
                    pending.ready.set()
            self._pending.clear()

    def _read_stdout(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stdout is not None
        try:
            while True:
                line = process.stdout.readline(MAX_JSON_LINE + 2)
                if not line:
                    self._fail(BridgeError("disconnected", "ROS bridge process exited"))
                    return
                if len(line) > MAX_JSON_LINE + 1 or not line.endswith(b"\n"):
                    raise BridgeError("message_too_large", "Worker JSON exceeds 24 MiB or lacks a newline")
                try:
                    message = json.loads(line, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                except (ValueError, UnicodeError, RecursionError):
                    raise BridgeError("invalid_response", "Worker emitted invalid UTF-8 JSON") from None
                self._receive(message)
        except BridgeError as exc:
            self._fail(exc)
            # Do not leave a broken protocol producer blocked on the pipe.
            if process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass
        except (OSError, ValueError):
            self._fail(BridgeError("disconnected", "ROS bridge output closed"))

    def _receive(self, message: Any) -> None:
        if not isinstance(message, dict):
            raise BridgeError("invalid_response", "Worker message must be an object")
        if "event" in message:
            identifier = message.get("subscription_id")
            image = message.get("image")
            if message["event"] != "image" or not isinstance(identifier, str) or not 1 <= len(identifier) <= 128 or not isinstance(image, dict):
                raise BridgeError("invalid_response", "Worker emitted an invalid image event")
            encoded = image.get("data_base64")
            if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
                raise BridgeError("image_too_large", "Worker image exceeds 16 MiB")
            with self._state:
                if self._closing:
                    return
                if identifier not in self._events and len(self._events) >= MAX_SUBSCRIPTIONS:
                    self._events.popitem(last=False)
                self._events[identifier] = message
            return
        identifier = message.get("id")
        if type(identifier) is not int or not 1 <= identifier <= 2 ** 53 - 1 or type(message.get("ok")) is not bool:
            raise BridgeError("invalid_response", "Worker response needs an integer id and boolean ok")
        if message["ok"]:
            if "result" not in message:
                raise BridgeError("invalid_response", "Worker result is missing")
        else:
            error = message.get("error")
            if not isinstance(error, dict) or not isinstance(error.get("code"), str) or not 1 <= len(error["code"]) <= 64 or not isinstance(error.get("message"), str) or len(error["message"]) > 2048:
                raise BridgeError("invalid_response", "Worker error diagnostic exceeds protocol bounds")
        with self._state:
            pending = self._pending.get(identifier)
            if pending is None:
                # Late responses to timed out requests have no authority over a newer call.
                if identifier <= self._next_id:
                    return
                raise BridgeError("unexpected_response", "Worker emitted an unknown request id")
            if pending.ready.is_set():
                raise BridgeError("unexpected_response", "Worker emitted a duplicate response")
            pending.response = message
            pending.ready.set()

    def _read_stderr(self, process: subprocess.Popen[bytes]) -> None:
        assert process.stderr is not None
        try:
            while True:
                chunk = process.stderr.read1(4096)
                if not chunk:
                    return
                with self._state:
                    self._stderr.extend(chunk)
                    if len(self._stderr) > MAX_STDERR_BYTES:
                        del self._stderr[:-MAX_STDERR_BYTES]
        except (OSError, ValueError):
            return

    def _write_stdin(self, process: subprocess.Popen[bytes], writes: queue.Queue) -> None:
        assert process.stdin is not None
        try:
            while True:
                item = writes.get()
                if item is None:
                    return
                identifier, line = item
                with self._state:
                    if identifier not in self._pending or self._closing:
                        continue
                # Raw pipes may write partially; this thread alone owns writes.
                view = memoryview(line)
                while view:
                    if self._cancel_requested.is_set():
                        break
                    written = process.stdin.write(view)
                    if not written:
                        raise OSError("Worker input closed")
                    view = view[written:]
                if not self._cancel_requested.is_set():
                    process.stdin.flush()
        except (OSError, ValueError):
            self._fail(BridgeError("disconnected", "ROS bridge input closed"))
        finally:
            # Cancellation closes admission before stop, so a shutdown request
            # can no longer be enqueued. EOF still lets a responsive ROS worker
            # destroy its node/context. The sole writer owns pipe closure; a
            # blocked native write is handled by stop's bounded terminate path.
            try:
                process.stdin.close()
            except (OSError, ValueError):
                pass

    def stop(self, timeout: float = 2.0) -> None:
        timeout = _timeout(timeout)
        with self._lifecycle:
            process = self._process
            if process is not None:
                # Shutdown request has a bounded window even with a hung peer.
                if self.running:
                    try:
                        self.request("shutdown", timeout=min(timeout, 0.5))
                    except BridgeError:
                        pass
                with self._state:
                    self._closing = True
                    self._events.clear()
                self._fail(BridgeError("stopped", "ROS bridge was stopped"))
                try:
                    self._writes.put_nowait(None)
                except queue.Full:
                    # Pending calls have been invalidated; discard their queued writes.
                    while True:
                        try:
                            self._writes.get_nowait()
                        except queue.Empty:
                            break
                    self._writes.put_nowait(None)
                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=min(timeout, 1.0))
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=1.0)
                for thread in self._threads:
                    thread.join(timeout=1.0)
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            # Buffered input may retain a cancelled partial write.
                            pass
                self._threads.clear()
                with self._state:
                    self._process = None
            if self._source_dir is not None:
                self._source_dir.cleanup()
                self._source_dir = None

    def __enter__(self) -> RosBridgeClient:
        self.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self.stop()
