"""Bounded subprocess host with exact inputs and process-tree cleanup."""

from __future__ import annotations

import codecs
from dataclasses import replace
import hashlib
import logging
import math
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .contracts import (
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessStream,
    ProcessTerminalReceipt,
    ProcessTerminalState,
)
from .protocol import (
    ProcessProtocolError,
    ProcessProtocolMessage,
    decode_protocol_line,
    encode_control_message,
    encode_stop_message,
)

logger = logging.getLogger("runtime.process_host")


class ProcessLaunchError(RuntimeError):
    """Preflight or process creation failed before a managed run existed."""


class _BoundedBytes:
    def __init__(self, limit: int) -> None:
        self._limit = int(limit)
        self._tail = bytearray()
        self._total = 0
        self._lock = threading.Lock()

    def append(self, value: bytes) -> None:
        if not value:
            return
        with self._lock:
            self._total += len(value)
            self._tail.extend(value)
            overflow = len(self._tail) - self._limit
            if overflow > 0:
                del self._tail[:overflow]

    def snapshot(self) -> tuple[bytes, int, bool]:
        with self._lock:
            return bytes(self._tail), self._total, self._total > self._limit


class ControlledProcessHost:
    def start(
        self,
        spec: ProcessLaunchSpec,
        *,
        on_output: Callable[[ProcessStream, str], None] | None = None,
        on_protocol_event: Callable[[ProcessProtocolMessage], None] | None = None,
        on_terminal: Callable[[ProcessTerminalReceipt], None] | None = None,
        before_spawn: Callable[[], None] | None = None,
    ) -> "ControlledProcessSession":
        if not isinstance(spec, ProcessLaunchSpec):
            raise TypeError("spec must be a ProcessLaunchSpec")
        _preflight(spec)
        environment = _build_environment(spec)
        # Hashing the subject can outlive a caller’s lease. Refuse before acquiring a Job or spawning.
        if before_spawn is not None:
            before_spawn()
        job = None
        linux_session = None
        if spec.linux_session_containment:
            from screph_process.linux_session import LinuxOwnedSession, require_linux_session_support

            try:
                require_linux_session_support()
            except Exception as exc:
                raise ProcessLaunchError(str(exc)) from exc
        startupinfo = None
        creationflags = 0
        start_new_session = False
        if sys.platform == "win32":
            from screph_process.windows_job import WINDOWS_CREATE_SUSPENDED, WindowsJob

            job = WindowsJob()
            creationflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | WINDOWS_CREATE_SUSPENDED
            )
        else:
            start_new_session = True
        try:
            process = subprocess.Popen(
                [spec.executable, *spec.argv],
                cwd=spec.cwd,
                env=environment,
                stdin=(
                    subprocess.PIPE
                    if (
                        spec.protocol_mode in (ProcessProtocolMode.NDJSON_V1, ProcessProtocolMode.RAW_DUPLEX)
                        or spec.subject_payload is not None
                    )
                    else subprocess.DEVNULL
                ),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                bufsize=0,
                creationflags=creationflags,
                start_new_session=start_new_session,
                startupinfo=startupinfo,
            )
            if job is not None:
                job.assign_and_resume(int(process._handle), process.pid)
            if spec.linux_session_containment:
                linux_session = LinuxOwnedSession(process.pid)
            if spec.subject_payload is not None:
                if process.stdin is None:
                    raise ProcessLaunchError(
                        "controlled subject activation pipe is unavailable"
                    )
                process.stdin.write(spec.subject_payload)
                process.stdin.close()
        except Exception as exc:
            cleanup_error = ""
            if "process" in locals():
                try:
                    if linux_session is not None:
                        linux_session.signal_leader(signal.SIGKILL)
                        # Keep the owned leader unreaped during exceptional
                        # activation cleanup too.
                        deadline = time.monotonic() + 3.0
                        while not linux_session.has_exited() and time.monotonic() < deadline:
                            time.sleep(.01)
                        _cleanup, cleanup_error = linux_session.cleanup()
                        linux_session.close()
                        process.wait(timeout=3.0)
                    elif spec.linux_session_containment:
                        # Capture failed before session ownership was usable.
                        # The unreaped Popen child still reserves its PID.
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=3.0)
                        cleanup_error = "Linux session ownership capture failed; session cleanup was not verified"
                    else:
                        process.kill()
                except Exception as cleanup_exc:
                    cleanup_error = f"cleanup failed: {type(cleanup_exc).__name__}: {cleanup_exc}"
                finally:
                    if linux_session is not None:
                        linux_session.close()
            if job is not None:
                job.close()
            raise ProcessLaunchError(
                f"controlled process creation failed: {type(exc).__name__}: {exc}"
                + (f"; {cleanup_error}" if cleanup_error else "")
            ) from exc
        return ControlledProcessSession(
            spec,
            process,
            windows_job=job,
            linux_session=linux_session,
            on_output=on_output,
            on_protocol_event=on_protocol_event,
            on_terminal=on_terminal,
        )


class ControlledProcessSession:
    def __init__(
        self,
        spec: ProcessLaunchSpec,
        process: subprocess.Popen[bytes],
        *,
        windows_job,
        linux_session=None,
        on_output: Callable[[ProcessStream, str], None] | None,
        on_protocol_event: Callable[[ProcessProtocolMessage], None] | None,
        on_terminal: Callable[[ProcessTerminalReceipt], None] | None,
    ) -> None:
        self.spec = spec
        self._process = process
        self._windows_job = windows_job
        self._linux_session = linux_session
        self._on_output = on_output
        self._on_protocol_event = on_protocol_event
        self._on_terminal = on_terminal
        self._stdout = _BoundedBytes(spec.stdout_limit_bytes)
        self._stderr = _BoundedBytes(spec.stderr_limit_bytes)
        self._started_at = datetime.now(timezone.utc)
        self._started_clock = time.monotonic()
        self._done = threading.Event()
        self._lock = threading.RLock()
        self._cleanup_lock = threading.Lock()
        self._tree_cleanup_result: tuple[str, str] | None = None
        self._receipt: ProcessTerminalReceipt | None = None
        self._stop_requested = False
        self._stop_reason = ""
        self._stop_deadline: float | None = None
        self._timed_out = False
        self._forced_termination = False
        self._protocol_error = ""
        self._protocol_ready = False
        self._protocol_terminal: ProcessProtocolMessage | None = None
        self._control_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=128)
        self._writer_thread: threading.Thread | None = None
        if spec.protocol_mode in (ProcessProtocolMode.NDJSON_V1, ProcessProtocolMode.RAW_DUPLEX):
            self._writer_thread = threading.Thread(
                target=self._write_controls,
                name=f"process-stdin-{spec.launch_id}", daemon=True,
            )
            self._writer_thread.start()
        self._reader_threads = (
            threading.Thread(
                target=self._read_stdout,
                name=f"process-stdout-{spec.launch_id}",
                daemon=True,
            ),
            threading.Thread(
                target=self._read_stderr,
                name=f"process-stderr-{spec.launch_id}",
                daemon=True,
            ),
        )
        for thread in self._reader_threads:
            thread.start()
        self._monitor_thread = threading.Thread(
            target=self._monitor,
            name=f"process-monitor-{spec.launch_id}",
            daemon=True,
        )
        self._monitor_thread.start()

    @property
    def pid(self) -> int:
        return int(self._process.pid)

    @property
    def is_running(self) -> bool:
        return not self._done.is_set() and not self._has_exited()

    def _has_exited(self) -> bool:
        if self._linux_session is not None:
            return self._linux_session.has_exited()
        return self._process.poll() is not None

    def request_stop(self, reason: str = "stop requested") -> bool:
        normalized = str(reason or "").strip() or "stop requested"
        with self._lock:
            if self._done.is_set() or self._has_exited():
                return False
            if self._stop_requested:
                return False
            self._stop_requested = True
            self._stop_reason = normalized
            self._stop_deadline = (
                time.monotonic() + self.spec.stop_grace_seconds
            )
            if self.spec.protocol_mode is ProcessProtocolMode.NDJSON_V1:
                # Cancellation must not wait behind queued input, or block the
                # caller if an unresponsive child has stopped reading stdin.
                self._discard_controls()
                self._control_queue.put_nowait(encode_stop_message(normalized))
            else:
                self._discard_controls()
                self._soft_terminate()
            return True

    def send_control(self, payload: dict) -> bool:
        """Queue bounded typed input; never perform pipe I/O on the caller thread.

        Only NDJSON children accept controls. Their owner defines and validates
        the application protocol; this does not grant access to another session.
        """
        if self.spec.protocol_mode is not ProcessProtocolMode.NDJSON_V1:
            raise ValueError("control input requires the NDJSON process protocol")
        frame = encode_control_message(
            payload, maximum_bytes=min(self.spec.protocol_line_limit_bytes, 65536),
        )
        return self._enqueue_input(frame)

    def send_input(self, data: bytes) -> bool:
        """Queue opaque owner-framed input for a UTF-8 duplex process.

        The consumer owns framing, response IDs and commands (for example DAP).
        This host owns bounded, nonblocking input and the process tree. Ordinary
        RAW programs and NDJSON children cannot receive this untyped input.
        """
        if self.spec.protocol_mode is not ProcessProtocolMode.RAW_DUPLEX:
            raise ValueError("raw input requires the duplex process protocol")
        if not isinstance(data, bytes) or not 0 < len(data) <= min(self.spec.protocol_line_limit_bytes, 65536):
            raise ValueError("duplex input must contain 1..65536 bounded bytes")
        return self._enqueue_input(data)

    def _enqueue_input(self, frame: bytes) -> bool:
        with self._lock:
            if self._stop_requested or self._done.is_set() or self._has_exited():
                return False
            try:
                self._control_queue.put_nowait(frame)
            except queue.Full as exc:
                raise BufferError("controlled process input queue is full") from exc
        return True

    def _discard_controls(self) -> None:
        while True:
            try:
                self._control_queue.get_nowait()
            except queue.Empty:
                return

    def _write_controls(self) -> None:
        stream = self._process.stdin
        if stream is None:
            return
        try:
            while True:
                frame = self._control_queue.get()
                if frame is None:
                    return
                # Unbuffered pipes can perform partial writes.
                remaining = memoryview(frame)
                while remaining:
                    written = stream.write(remaining)
                    if not written:
                        raise BrokenPipeError("controlled stdin closed")
                    remaining = remaining[written:]
                stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            if not self._has_exited() and not self._stop_requested:
                self._set_protocol_error("controlled stdin writer failed")

    def stop(self, reason: str = "stop requested") -> ProcessTerminalReceipt:
        self.request_stop(reason)
        timeout = self.spec.stop_grace_seconds + 10.0
        return self.wait(timeout=timeout)

    def wait(self, timeout: float | None = None) -> ProcessTerminalReceipt:
        if not self._done.wait(timeout):
            raise TimeoutError(
                f"controlled process {self.spec.launch_id} is still running"
            )
        assert self._receipt is not None
        return self._receipt

    def close(self) -> None:
        if not self._done.is_set():
            self.request_stop("session closed")
            self.wait(timeout=self.spec.stop_grace_seconds + 10.0)

    def retry_cleanup(self, *, timeout: float = 2.0) -> ProcessTerminalReceipt:
        """Drain retained authority after terminal; never rerun or change the outcome.

        The original immutable receipt remains historical. No terminal callback is
        repeated. A failed retry keeps the exact Job and reports incomplete cleanup;
        a lost authority is never reconstructed from a PID.
        """
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or not 0 <= timeout <= 150):
            raise ValueError("cleanup timeout must be finite and between 0 and 150 seconds")
        if not self._done.is_set():
            raise RuntimeError("cleanup retry requires a terminal process session")
        deadline = time.monotonic() + timeout
        if not self._cleanup_lock.acquire(timeout=timeout):
            with self._lock:
                return replace(self._receipt, process_tree_cleanup_error="cleanup retry is busy")
        try:
            with self._lock:
                previous = self._receipt
            assert previous is not None
            if self._windows_job is not None:
                cleanup, error = self._cleanup_windows_job(deadline)
                self._tree_cleanup_result = (cleanup, error)
            elif self._tree_cleanup_result is not None:
                cleanup, error = self._tree_cleanup_result
            else:
                cleanup, error = previous.process_tree_cleanup, "cleanup authority is unavailable"
            # Never repeat POSIX PID/group operations after the leader was reaped.
            for thread in self._reader_threads:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
            stream_error = self._close_stdin(deadline=deadline)
            if any(thread.is_alive() for thread in self._reader_threads):
                stream_error = "process output readers have not drained"
            if stream_error:
                error = "; ".join(filter(None, (error, stream_error)))[:4096]
            receipt = replace(previous, process_tree_cleanup=cleanup,
                              process_tree_cleanup_error=error)
            with self._lock:
                self._receipt = receipt
            return receipt
        finally:
            self._cleanup_lock.release()

    def _read_stdout(self) -> None:
        pipe = self._process.stdout
        if pipe is None:
            return
        if self.spec.protocol_mode is ProcessProtocolMode.NDJSON_V1:
            self._read_protocol_stream(pipe)
            return
        self._read_text_stream(pipe, ProcessStream.STDOUT, self._stdout)

    def _read_stderr(self) -> None:
        pipe = self._process.stderr
        if pipe is None:
            return
        self._read_text_stream(pipe, ProcessStream.STDERR, self._stderr)

    def _read_text_stream(self, pipe, stream: ProcessStream, buffer: _BoundedBytes) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(
            errors="strict" if self.spec.protocol_mode is ProcessProtocolMode.RAW_DUPLEX else "replace")
        try:
            while True:
                chunk = pipe.read(8192)
                if not chunk:
                    break
                buffer.append(chunk)
                text = decoder.decode(chunk)
                if text:
                    self._emit_output(stream, text)
            tail = decoder.decode(b"", final=True)
            if tail:
                self._emit_output(stream, tail)
        except Exception as exc:
            self._set_protocol_error(
                f"{stream.value} reader failed: {type(exc).__name__}: {exc}"
            )
        finally:
            # The reader owns this pipe until EOF/error. A completed session can
            # stay retained by its consumer; releasing the handle must not depend on GC.
            try:
                pipe.close()
            except OSError as exc:
                self._set_protocol_error(
                    f"{stream.value} reader close failed: {type(exc).__name__}: {exc}"
                )

    def _read_protocol_stream(self, pipe) -> None:
        pending = bytearray()
        try:
            while True:
                chunk = pipe.read(8192)
                if not chunk:
                    break
                self._stdout.append(chunk)
                pending.extend(chunk)
                while True:
                    newline = pending.find(b"\n")
                    if newline < 0:
                        break
                    raw_line = bytes(pending[:newline])
                    del pending[: newline + 1]
                    if raw_line.endswith(b"\r"):
                        raw_line = raw_line[:-1]
                    self._accept_protocol_line(raw_line)
                if len(pending) > self.spec.protocol_line_limit_bytes:
                    self._set_protocol_error(
                        "protocol line exceeds the configured byte limit"
                    )
                    pending.clear()
            if pending:
                self._set_protocol_error("protocol stream ended with a partial line")
        except Exception as exc:
            self._set_protocol_error(
                f"protocol reader failed: {type(exc).__name__}: {exc}"
            )
        finally:
            try:
                pipe.close()
            except OSError as exc:
                self._set_protocol_error(
                    f"protocol reader close failed: {type(exc).__name__}: {exc}"
                )

    def _accept_protocol_line(self, line: bytes) -> None:
        try:
            message = decode_protocol_line(
                line,
                maximum_bytes=self.spec.protocol_line_limit_bytes,
            )
        except ProcessProtocolError as exc:
            self._set_protocol_error(str(exc))
            return
        with self._lock:
            if self._protocol_error:
                return
            if self._protocol_terminal is not None:
                self._protocol_error = "protocol emitted data after terminal"
                return
            if message.message_type == "ready":
                if self._protocol_ready:
                    self._protocol_error = "protocol emitted duplicate ready"
                    return
                self._protocol_ready = True
            elif not self._protocol_ready:
                self._protocol_error = "protocol message arrived before ready"
                return
            if message.message_type == "terminal":
                self._protocol_terminal = message
        self._safe_callback(self._on_protocol_event, message)

    def _monitor(self) -> None:
        timeout_deadline = (
            self._started_clock + self.spec.timeout_seconds
            if self.spec.timeout_seconds is not None
            else None
        )
        while not self._has_exited():
            now = time.monotonic()
            request_timeout_stop = False
            with self._lock:
                if timeout_deadline is not None and now >= timeout_deadline:
                    self._timed_out = True
                    if not self._stop_requested:
                        request_timeout_stop = True
                stop_deadline = self._stop_deadline
                should_force = (
                    self._stop_requested
                    and stop_deadline is not None
                    and now >= stop_deadline
                )
            if request_timeout_stop:
                self.request_stop("process timeout")
            if should_force and not self._has_exited():
                self._force_terminate()
            time.sleep(0.02)
        if self._linux_session is not None:
            cleanup, cleanup_error = self._cleanup_process_tree()
            # This is the only reap on the opted-in path. Retaining the zombie
            # until cleanup prevents a reused PID/SID from granting authority.
            exit_code = int(self._process.wait())
            self._linux_session.close()
        else:
            exit_code = int(self._process.wait())
            cleanup, cleanup_error = self._cleanup_process_tree()
        for thread in self._reader_threads:
            thread.join(timeout=2.0)
        if any(thread.is_alive() for thread in self._reader_threads):
            self._set_protocol_error("process output reader did not terminate")
        stream_error = self._close_stdin()
        if any(thread.is_alive() for thread in self._reader_threads):
            stream_error = "process output readers have not drained"
        if stream_error:
            cleanup_error = "; ".join(filter(None, (cleanup_error, stream_error)))[:4096]
        completed_at = datetime.now(timezone.utc)
        receipt = self._build_receipt(
            exit_code,
            completed_at,
            process_tree_cleanup=cleanup,
            process_tree_cleanup_error=cleanup_error,
        )
        with self._lock:
            self._receipt = receipt
        self._done.set()
        self._safe_callback(self._on_terminal, receipt)

    def _build_receipt(
        self,
        exit_code: int,
        completed_at: datetime,
        *,
        process_tree_cleanup: str,
        process_tree_cleanup_error: str,
    ) -> ProcessTerminalReceipt:
        stdout, stdout_total, stdout_truncated = self._stdout.snapshot()
        stderr, stderr_total, stderr_truncated = self._stderr.snapshot()
        with self._lock:
            terminal = self._protocol_terminal
            protocol_error = self._protocol_error
            stop_requested = self._stop_requested
            stop_reason = self._stop_reason
            timed_out = self._timed_out
            forced = self._forced_termination
        terminal_status = ""
        terminal_summary = ""
        terminal_result = {}
        if terminal is not None:
            terminal_status = str(terminal.payload["status"])
            terminal_summary = str(terminal.payload["summary"])
            terminal_result = dict(terminal.payload["result"])
        if (
            self.spec.protocol_mode is ProcessProtocolMode.NDJSON_V1
            and terminal is None
            and not protocol_error
        ):
            protocol_error = "protocol stream ended without terminal"
        if timed_out:
            state = ProcessTerminalState.TIMED_OUT
        elif protocol_error:
            state = ProcessTerminalState.PROTOCOL_ERROR
        elif process_tree_cleanup_error:
            state = ProcessTerminalState.FAILED
        elif stop_requested or terminal_status == "cancelled":
            state = ProcessTerminalState.CANCELLED
        elif (
            exit_code == 0
            and (
                self.spec.protocol_mode in (ProcessProtocolMode.RAW, ProcessProtocolMode.RAW_DUPLEX)
                or terminal_status == "succeeded"
            )
        ):
            state = ProcessTerminalState.COMPLETED
        else:
            state = ProcessTerminalState.FAILED
        return ProcessTerminalReceipt(
            launch_id=self.spec.launch_id,
            subject_id=self.spec.subject.subject_id,
            subject_revision=self.spec.subject.subject_revision,
            subject_digest=self.spec.subject.digest,
            state=state,
            exit_code=exit_code,
            started_at=self._started_at,
            completed_at=completed_at,
            duration_ms=max(
                0,
                int((time.monotonic() - self._started_clock) * 1000),
            ),
            stdout_tail=stdout.decode("utf-8", errors="replace"),
            stderr_tail=stderr.decode("utf-8", errors="replace"),
            stdout_total_bytes=stdout_total,
            stderr_total_bytes=stderr_total,
            stdout_truncated=stdout_truncated,
            stderr_truncated=stderr_truncated,
            containment=(
                "windows_job"
                if sys.platform == "win32"
                else "linux_owned_session" if self._linux_session is not None
                else "posix_process_group"
            ),
            process_tree_cleanup=process_tree_cleanup,
            process_tree_cleanup_error=process_tree_cleanup_error,
            protocol_terminal_status=terminal_status,
            protocol_terminal_summary=terminal_summary,
            protocol_result=terminal_result,
            protocol_error=protocol_error,
            stop_requested=stop_requested,
            stop_reason=stop_reason,
            forced_termination=forced,
        )

    def _cleanup_process_tree(self) -> tuple[str, str]:
        """Release containment only after ensuring descendants cannot outlive it."""

        with self._cleanup_lock:
            result = self._cleanup_process_tree_owned()
            self._tree_cleanup_result = result
            return result

    def _cleanup_windows_job(self, deadline: float) -> tuple[str, str]:
        job = self._windows_job
        assert job is not None
        try:
            job.terminate(1)
            while not job.is_empty():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return "job_cleanup_pending", "original Job still contains processes"
                time.sleep(min(0.01, remaining))
            job.close()
        except Exception as exc:
            logger.exception("Failed to drain controlled process Job Object")
            return "job_cleanup_failed", f"{type(exc).__name__}: {exc}"[:4096]
        self._windows_job = None
        return "job_terminated_and_closed", ""

    def _cleanup_process_tree_owned(self) -> tuple[str, str]:

        if self._linux_session is not None:
            return self._linux_session.cleanup()
        if self._windows_job is not None:
            return self._cleanup_windows_job(time.monotonic() + 2.0)
        try:
            os.killpg(self._process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return "process_group_already_empty", ""
        except OSError as exc:
            logger.exception("Failed to clean controlled POSIX process group")
            return (
                "process_group_cleanup_failed",
                f"{type(exc).__name__}: {exc}"[:4096],
            )
        return "process_group_kill_sent", ""

    def _soft_terminate(self) -> None:
        if self._has_exited():
            return
        try:
            if self._linux_session is not None:
                self._linux_session.signal_leader(signal.SIGTERM)
            elif sys.platform == "win32":
                self._process.terminate()
            else:
                os.killpg(self._process.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass

    def _force_terminate(self) -> None:
        with self._lock:
            if self._forced_termination or self._has_exited():
                return
            self._forced_termination = True
        try:
            if self._linux_session is not None:
                self._linux_session.signal_leader(signal.SIGKILL)
            elif self._windows_job is not None:
                self._windows_job.terminate(1)
            elif sys.platform != "win32":
                os.killpg(self._process.pid, signal.SIGKILL)
            else:
                self._process.kill()
        except (OSError, ProcessLookupError):
            if self._linux_session is not None:
                logger.exception("Failed to signal controlled Linux session leader")
                return
            try:
                self._process.kill()
            except OSError:
                pass

    def _close_stdin(self, *, deadline: float | None = None) -> str:
        if deadline is None:
            deadline = time.monotonic() + 2.0
        self._discard_controls()
        self._control_queue.put_nowait(None)
        if self._writer_thread is not None:
            self._writer_thread.join(timeout=max(0.0, deadline - time.monotonic()))
            if self._writer_thread.is_alive():
                return "process input writer has not drained"
        stream = self._process.stdin
        if stream is not None:
            try:
                stream.close()
            except OSError as exc:
                return f"process stdin close failed: {type(exc).__name__}: {exc}"[:4096]
        return ""

    def _set_protocol_error(self, message: str) -> None:
        normalized = str(message or "").strip()
        if not normalized:
            return
        terminate = False
        with self._lock:
            if not self._protocol_error:
                self._protocol_error = normalized[:4096]
                if not self._has_exited() and not self._stop_requested:
                    self._stop_requested = True
                    self._stop_reason = "protocol error"
                    self._stop_deadline = (
                        time.monotonic() + self.spec.stop_grace_seconds
                    )
                    terminate = True
        if terminate:
            self._soft_terminate()

    def _emit_output(self, stream: ProcessStream, text: str) -> None:
        self._safe_callback(self._on_output, stream, text)

    @staticmethod
    def _safe_callback(callback, *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            logger.exception("Controlled process observer failed")


def _preflight(spec: ProcessLaunchSpec) -> None:
    executable = Path(spec.executable)
    if not executable.is_file():
        raise ProcessLaunchError(f"executable does not exist: {executable}")
    cwd = Path(spec.cwd)
    if not cwd.is_dir():
        raise ProcessLaunchError(f"working directory does not exist: {cwd}")
    if spec.subject_payload is not None:
        return
    subject = Path(spec.subject.file_path)
    if not subject.is_file():
        raise ProcessLaunchError(f"process subject does not exist: {subject}")
    digest = hashlib.sha256()
    try:
        with subject.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ProcessLaunchError(f"process subject could not be read: {exc}") from exc
    actual = "sha256:" + digest.hexdigest()
    if actual != spec.subject.digest:
        raise ProcessLaunchError(
            "process subject digest mismatch: "
            f"expected {spec.subject.digest}, got {actual}"
        )


def _build_environment(spec: ProcessLaunchSpec) -> dict[str, str]:
    source = dict(os.environ)
    if sys.platform == "win32":
        by_identity = {key.casefold(): (key, value) for key, value in source.items()}
        missing = tuple(
            name
            for name in spec.inherited_environment
            if name.casefold() not in by_identity
        )
    else:
        missing = tuple(
            name for name in spec.inherited_environment if name not in source
        )
    if missing:
        raise ProcessLaunchError(
            "allowlisted environment variables are unavailable: "
            + ", ".join(missing)
        )
    if sys.platform == "win32":
        environment = {
            by_identity[name.casefold()][0]: by_identity[name.casefold()][1]
            for name in spec.inherited_environment
        }
    else:
        environment = {
            name: source[name]
            for name in spec.inherited_environment
        }
    for name, value in spec.environment.items():
        if sys.platform == "win32":
            for existing in tuple(environment):
                if existing.casefold() == name.casefold():
                    del environment[existing]
        environment[name] = value
    return environment


__all__ = [
    "ControlledProcessHost",
    "ControlledProcessSession",
    "ProcessLaunchError",
]
