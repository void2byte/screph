"""Bounded byte/thread owner for contained private worker processes."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from collections.abc import Mapping
import math
import re
import threading

from .platform_support import current_platform

_MAX_STDOUT_BYTES = 128 * 1024 * 1024 + 4096 + 4
_MAX_COMMAND_BYTES = 64 * 1024 * 1024
_MAX_STDERR_BYTES = 1024 * 1024


def exception_details(error):
    """Bounded codes only; exception text may contain credentials or input."""
    result = []
    for _ in range(3):
        if error is None:
            break
        item = {"type": type(error).__name__[:80]}
        code = getattr(error, "code", None)
        if type(code) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,127}", code):
            item["code"] = code
        for name in ("winerror", "errno"):
            value = getattr(error, name, None)
            if type(value) is int and -(1 << 31) <= value <= 0xffffffff:
                item[name] = value
        result.append(item)
        error = error.__cause__
    return result


@dataclass(frozen=True)
class ProcessTransportCleanupReceipt:
    """Platform-labelled cleanup evidence, not a device/kernel I/O guarantee."""

    root_reaped: bool
    exit_code: int | None
    streams_expected: tuple[str, ...]
    streams_closed: tuple[str, ...]
    containment_kind: str
    process_tree_cleanup: str
    containment_released: bool
    errors: tuple[str, ...]

    @property
    def complete(self) -> bool:
        successful_statuses = {
            "none": {"not_started"},
            "windows_job": {"not_started", "job_terminated_and_closed"},
            "linux_owned_session": {"not_started", "session_empty"},
            "linux_scope": {"not_started", "cgroup_empty", "gate_stopped"},
        }
        return (
            self.root_reaped
            and self.streams_closed == self.streams_expected
            and self.process_tree_cleanup in successful_statuses.get(self.containment_kind, set())
            and self.containment_released
            and not self.errors
        )

    def to_dict(self):
        return {**asdict(self), "complete": self.complete}


def _create_process_owner(cleanup_error, containment="session"):
    platform = current_platform()
    if platform == "windows":
        from .pipe_transport_windows import WindowsPipeProcessOwner
        return WindowsPipeProcessOwner(cleanup_error, process_tree=containment == "process_tree")
    if platform == "linux":
        if containment == "process_tree":
            from .pipe_transport_linux_scope import LinuxScopePipeProcessOwner
            return LinuxScopePipeProcessOwner(cleanup_error)
        from .pipe_transport_linux import LinuxPipeProcessOwner
        return LinuxPipeProcessOwner(cleanup_error)
    raise RuntimeError("Process pipe transport is unavailable on this platform")


class BoundedProcessTransport:
    """One bounded I/O thread; the platform owner exclusively manages OS resources."""

    def __init__(self, command, *, max_command_bytes, max_stdout_bytes, cwd=None,
                 containment="session", env=None, max_stderr_bytes=0, process_owner_factory=None):
        if type(max_command_bytes) is not int or not 0 < max_command_bytes <= _MAX_COMMAND_BYTES:
            raise ValueError("Process command budget must be a bounded positive integer")
        if type(max_stdout_bytes) is not int or not 0 < max_stdout_bytes <= _MAX_STDOUT_BYTES:
            raise ValueError("Process output budget must be a bounded positive integer")
        if containment not in {"session", "process_tree"}:
            raise ValueError("Process containment must be session or process_tree")
        if process_owner_factory is not None and not callable(process_owner_factory):
            raise ValueError("Process owner factory must be callable")
        if type(max_stderr_bytes) is not int or not 0 <= max_stderr_bytes <= _MAX_STDERR_BYTES:
            raise ValueError("Process stderr budget must be a bounded nonnegative integer")
        if env is not None and (not isinstance(env, Mapping) or any(
                type(key) is not str or type(value) is not str or not key
                or "=" in key or "\x00" in key or "\x00" in value
                for key, value in env.items())):
            raise ValueError("Process environment must contain exact strings")
        self.command = tuple(command)
        self._cwd = cwd
        self._containment = containment
        self._process_owner_factory = process_owner_factory
        self._env = dict(env) if env is not None else None
        self._max_command_bytes = max_command_bytes
        self._max_stdout_bytes = max_stdout_bytes
        self._max_stderr_bytes = max_stderr_bytes
        self._lock = threading.Lock()
        self._commands = deque()
        self._stdout = bytearray()
        self._stderr_bytes = 0
        self._stderr = bytearray()
        self._owner = None
        self._kill_requested = threading.Event()
        # GUI interruption never waits for launch/cleanup to release this lock.
        self._owner_guard = threading.Lock()
        self._cleanup_started = False
        self._cleanup_errors = []
        self._cleanup_receipt = None
        self._error = ""
        self._error_details = []
        self._exit_code = None
        self._target_status = None
        self._target_exit_code = None
        self._guardian_exit_code = None
        self._target_status_unobservable_after_stop = False
        self._target_observed_alive_before_stop = False
        self._windows_forced_stop_confirmed = False
        self._closed_streams = set()
        # Set when stdout/stderr bytes arrive or the I/O owner ends; cleared by drain().
        self._output = threading.Event()
        self._thread = threading.Thread(target=self._run, name="process-pipe-transport", daemon=True)

    def start(self):
        try:
            self._thread.start()
        except BaseException as exc:
            with self._lock:
                self._error = "process_transport_" + type(exc).__name__
                self._error_details = exception_details(exc)
                if not self._thread.is_alive() and self._owner is None:
                    self._cleanup_receipt = ProcessTransportCleanupReceipt(
                        True, -1, (), (), "none", "not_started", True, ())
                    self._exit_code = -1
            raise

    def send(self, data):
        if type(data) not in {bytes, bytearray, memoryview}:
            raise ValueError("Process command must contain bytes")
        size = data.nbytes if type(data) is memoryview else len(data)
        if not 0 < size <= self._max_command_bytes:
            raise ValueError("Process command exceeds its byte bound")
        data = bytes(data)
        with self._lock:
            if self._cleanup_started or self._cleanup_receipt is not None or self._kill_requested.is_set():
                raise RuntimeError("Process transport is stopping or closed")
            if len(self._commands) >= 2:
                raise RuntimeError("Process command queue is full")
            self._commands.append(data)
        self._wake_io()

    def _wake_io(self):
        """Let an event-driven platform owner write a queued command or stop at once."""
        with self._lock:
            owner = self._owner
        wake = getattr(owner, "wake", None)
        if wake is not None:
            wake()

    def wait_output(self, timeout):
        """Block until bytes were read from the process or its I/O owner ended.

        A consumer waits here instead of sleeping between ``drain`` calls: the
        wake-up is immediate, and only the timeout is rounded to the timer tick.
        """
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Process output wait must be finite and nonnegative")
        if not self._thread.is_alive():
            return True
        return self._output.wait(timeout)

    def snapshot(self):
        with self._lock:
            owner = self._owner
            process = owner.process if owner is not None else None
            contained = bool(owner is not None and owner.contained)
            return {
                "pid": process.pid if process is not None else 0,
                "running": contained and self._exit_code is None and not self._cleanup_started,
                "contained": contained,
                "error": self._error,
                "error_details": [dict(item) for item in self._error_details],
                "exit_code": self._exit_code,
                "target_status": self._target_status,
                "target_exit_code": self._target_exit_code,
                "guardian_exit_code": self._guardian_exit_code,
                "stop_requested": self._kill_requested.is_set(),
                "target_status_unobservable_after_stop": self._target_status_unobservable_after_stop,
                "target_observed_alive_before_stop": self._target_observed_alive_before_stop,
                "windows_forced_stop_confirmed": self._windows_forced_stop_confirmed,
                "thread_alive": self._thread.is_alive(),
                "launch_diagnostic": getattr(owner, "launch_diagnostic", None),
                "cleanup_errors": tuple(self._cleanup_errors),
                "cleanup": self._cleanup_receipt.to_dict() if self._cleanup_receipt is not None else None,
            }

    def drain(self):
        with self._lock:
            data, count = bytes(self._stdout), self._stderr_bytes
            self._stdout.clear()
            self._stderr_bytes = 0
            self._output.clear()
            return data, count

    def stderr_text(self):
        """Read only the explicitly admitted stderr tail; default retains none."""
        with self._lock:
            return bytes(self._stderr).decode("utf-8", errors="replace").strip()

    def retry_cleanup(self, *, timeout=2.0):
        """One explicit worker-side retry after the I/O thread has returned.

        No active transport is replaced and no numeric process identity is
        adopted. Domain owners must still check both receipt and thread exit.
        """
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or not 0 < timeout <= 150:
            raise ValueError("Process cleanup timeout must be finite and bounded")
        if self._thread.is_alive():
            return False
        with self._lock:
            receipt = self._cleanup_receipt
            owner = self._owner
            if receipt is None:
                return False
            if receipt.complete:
                return True
        with self._owner_guard:
            if owner is not None and hasattr(owner, "prepare_retry"):
                owner.prepare_retry()
            self._cleanup_owned(owner, timeout=timeout, retry=True, guarded=True)
        with self._lock:
            return self._cleanup_receipt.complete

    def kill(self):
        if self._kill_requested.is_set():
            return
        self._kill_requested.set()
        self._wake_io()
        with self._lock:
            owner = self._owner
        request_stop = getattr(owner, "request_stop", None)
        if request_stop is not None:
            request_stop()
        if not self._owner_guard.acquire(blocking=False):
            return
        try:
            with self._lock:
                owner, receipt = self._owner, self._cleanup_receipt
            if owner is not None and receipt is None:
                # Windows must interrupt a possible native pipe write. Linux
                # pipes are nonblocking; only its I/O owner performs OS cleanup.
                owner.interrupt()
        finally:
            self._owner_guard.release()

    def _cleanup_error(self, stage, exc):
        # Native messages can expose URL credentials. Preserve stage/type only.
        with self._lock:
            self._cleanup_errors.append(stage + ":" + type(exc).__name__)

    def _read_pipes(self, owner):
        for stream, is_stdout in ((owner.process.stdout, True), (owner.process.stderr, False)):
            budget = 1024 * 1024
            while budget > 0:
                data = owner.read_available(stream, budget)
                if not data:
                    break
                budget -= len(data)
                with self._lock:
                    if is_stdout:
                        if len(self._stdout) + len(data) > self._max_stdout_bytes:
                            raise ValueError("Process pipe buffer exceeds its byte bound")
                        self._stdout.extend(data)
                    else:
                        self._stderr_bytes = min((1 << 63) - 1, self._stderr_bytes + len(data))
                        if self._max_stderr_bytes:
                            self._stderr.extend(data[-self._max_stderr_bytes:])
                            del self._stderr[:-self._max_stderr_bytes]
                    self._output.set()

    def _capture_target_status(self, owner):
        # Only the I/O/cleanup owner observes native status. GUI snapshots read
        # these immutable cached values without polling/reaping a guardian.
        with self._lock:
            self._target_status = getattr(owner, "target_status", None)
            self._target_exit_code = getattr(owner, "target_exit_code", None)
            self._guardian_exit_code = getattr(owner, "guardian_exit_code", None)
            self._target_status_unobservable_after_stop = getattr(owner, "target_status_unobservable_after_stop", False)
            self._target_observed_alive_before_stop = getattr(owner, "target_observed_alive_before_stop", False)
            self._windows_forced_stop_confirmed = getattr(owner, "windows_forced_stop_confirmed", False)

    def _run(self):
        owner = None
        try:
            owner = (self._process_owner_factory(self._cleanup_error) if self._process_owner_factory is not None
                     else _create_process_owner(self._cleanup_error, self._containment))
            with self._lock:
                self._owner = owner
            with self._owner_guard:
                if self._kill_requested.is_set():
                    return
                owner.start(self.command, self._cwd, env=self._env)
            # No command reaches the worker before its platform owner has
            # confirmed containment. The first command is the activation barrier.
            pending = memoryview(b"")
            while not self._kill_requested.is_set():
                exited = owner.has_exited()
                self._capture_target_status(owner)
                if exited:
                    break
                if not pending:
                    with self._lock:
                        pending = memoryview(self._commands.popleft() if self._commands else b"")
                if pending:
                    written = owner.write_available(pending)
                    pending = pending[written:]
                self._read_pipes(owner)
                owner.wait_for_io(bool(pending), self._kill_requested, .002)
            self._read_pipes(owner)
        except BaseException as exc:
            with self._lock:
                self._error = "process_transport_" + type(exc).__name__
                self._error_details = exception_details(exc)
        finally:
            if owner is not None:
                self._capture_target_status(owner)
            self._output.set()
            try:
                self._cleanup_owned(owner)
            finally:
                self._output.set()

    def _cleanup_owned(self, owner, *, timeout=2.0, retry=False, guarded=False):
        """One bounded pass. Failed resources remain reachable from this transport."""
        with self._lock:
            self._cleanup_started = True
            self._commands.clear()
            if retry:
                self._cleanup_errors.clear()
        process = owner.process if owner is not None else None
        expected_streams = ("stdin", "stdout", "stderr") if process is not None else ()
        root_reaped, exit_code = process is None, -1 if process is None else None
        if owner is not None:
            def finish():
                try:
                    if hasattr(owner, "prepare_stop"):
                        owner.prepare_stop(self._kill_requested.is_set())
                    owner.signal_stop()
                except BaseException as exc:
                    self._cleanup_error("process_signal", exc)
                try:
                    return owner.finish_process(timeout=timeout)
                except BaseException as exc:
                    self._cleanup_error("root_reap", exc)
                    return False, None
            if guarded:
                root_reaped, exit_code = finish()
            else:
                with self._owner_guard:
                    root_reaped, exit_code = finish()
        with self._lock:
            self._exit_code = exit_code
        for name in expected_streams:
            if name in self._closed_streams:
                continue
            try:
                stream = getattr(process, name)
                if stream is not None:
                    stream.close()
                self._closed_streams.add(name)
            except BaseException as exc:
                self._cleanup_error(name + "_close", exc)
        def close_containment():
            if owner is not None:
                try:
                    owner.close_containment()
                except BaseException as exc:
                    self._cleanup_error("containment_close", exc)
                self._capture_target_status(owner)
            with self._lock:
                self._cleanup_receipt = ProcessTransportCleanupReceipt(
                    root_reaped, exit_code, expected_streams,
                    tuple(name for name in expected_streams if name in self._closed_streams),
                    owner.kind if owner is not None else "none",
                    owner.cleanup_status if owner is not None else "not_started",
                    owner.released if owner is not None else True,
                    tuple(self._cleanup_errors),
                )
        if guarded:
            close_containment()
        else:
            with self._owner_guard:
                close_containment()
