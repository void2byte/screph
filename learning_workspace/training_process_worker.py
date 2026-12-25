"""Bounded process/read ownership for the Learning GUI's process lane.

This module has no Qt dependency. Construction publishes intent and immutable
inputs only; one worker owns native calls, readers, files and cleanup retries.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import math
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import sys
import threading
import time

MAX_LINE_BYTES = 1024 * 1024
MAX_PENDING_EVENTS = 16
MAX_STDERR_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class TrainingProcessRequest:
    generation: int
    stage: str
    command: tuple[str, ...]
    cwd: str
    environment: tuple[tuple[str, str], ...]
    log_directory: str = ""
    activation_token: str = ""
    timeout_seconds: float = 3600.0
    cleanup_seconds: float = 3.0
    output_mode: str = "json_events"
    max_result_bytes: int = MAX_LINE_BYTES

    def __post_init__(self):
        if type(self.generation) is not int or not 0 < self.generation < 2**63:
            raise ValueError("Invalid process generation")
        if self.stage not in {"base-preparation", "preprocessing-preview", "runtime-probe", "attached-supervisor",
                              "evaluation", "inference", "sam2"}:
            raise ValueError("Invalid Learning process stage")
        if (type(self.command) is not tuple or not self.command
                or any(type(value) is not str or not value or "\0" in value for value in self.command)):
            raise ValueError("A selected process command is required")
        if type(self.cwd) is not str or not self.cwd or "\0" in self.cwd:
            raise ValueError("Invalid process cwd")
        if (type(self.environment) is not tuple or len(self.environment) > 4096
                or any(type(pair) is not tuple or len(pair) != 2
                       or any(type(value) is not str or "\0" in value for value in pair)
                       or not pair[0] or "=" in pair[0] for pair in self.environment)
                or len(dict(self.environment)) != len(self.environment)):
            raise ValueError("Invalid process environment")
        for value in (self.timeout_seconds, self.cleanup_seconds):
            if type(value) not in {int, float} or not math.isfinite(value) or value <= 0:
                raise ValueError("Process deadlines must be finite and positive")
        if (self.output_mode not in {"json_events", "json_result"}
                or type(self.max_result_bytes) is not int or not 1 <= self.max_result_bytes <= 32 * 1024 * 1024):
            raise ValueError("Invalid bounded worker output profile")
        if self.activation_token and (len(self.activation_token) > 256 or not self.activation_token.isascii()
                or any(char.isspace() or ord(char) < 33 for char in self.activation_token)):
            raise ValueError("Invalid supervisor activation token")


@dataclass(frozen=True, slots=True)
class TrainingProcessResult:
    request: TrainingProcessRequest
    exit_code: int | None
    cancelled: bool
    error_code: str | None
    message: str
    completed_event: dict | None
    stderr_text: str
    cleanup_complete: bool
    value: object = None


class _PipeReader:
    """Read only. The original owner, never this reader, closes its pipe."""
    def __init__(self, stream, channel, queue):
        self.stream, self.channel, self.queue = stream, channel, queue
        self.done = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.run, name=f"Learning-{channel}", daemon=True)

    def run(self):
        try:
            while True:
                chunk = self.stream.read(8192)
                if not chunk:
                    break
                if type(chunk) is not bytes or len(chunk) > 8192:
                    raise TypeError("Worker pipe returned non-bytes")
                try:
                    self.queue.put((self.channel, chunk), timeout=0.1)
                except Full:
                    self.error = "training_output_flood"
                    return
        except Exception:
            self.error = "training_pipe_read_failed"
        finally:
            self.done.set()


def _platform_owner(platform):
    if platform == "win32":
        from screph_process.windows_process_tree import WindowsProcessTreeOwner
        return WindowsProcessTreeOwner()
    if platform.startswith("linux"):
        from screph_process.linux_scope import LinuxScopeProcessOwner
        return LinuxScopeProcessOwner()
    raise RuntimeError("training_process_platform_unsupported")


class TrainingProcessWorker:
    """One retained run. All OS calls and cleanup run on its original thread.

    ``inner_guard`` is a worker-only, read-only cleanup observer. An admitted
    Linux supervisor needs separate proof for its relocated inner worker scope.
    The original Windows atomic Job contains its nested descendants.
    ``cancel_inner`` commits cancellation and must not signal an adopted PID.
    """
    def __init__(self, request: TrainingProcessRequest, *, owner_factory=None,
                 platform=None, lease_cleanup: Callable[[], bool] | None = None,
                 inner_guard=None, cancel_inner=None,
                 prepare: Callable[[TrainingProcessRequest], TrainingProcessRequest] | None = None,
                 post_cleanup: Callable[[object], object] | None = None):
        self.request = request
        self._launch_request = request
        self.prepare, self.post_cleanup = prepare, post_cleanup
        self.platform = sys.platform if platform is None else platform
        self.owner_factory = owner_factory or (lambda: _platform_owner(self.platform))
        self.lease_cleanup = lease_cleanup
        self.inner_guard, self.cancel_inner = inner_guard, cancel_inner
        self.stop_intent = threading.Event()
        self.retry_intent = threading.Event()
        self.events = Queue(MAX_PENDING_EVENTS)
        self._chunks = Queue(MAX_PENDING_EVENTS)
        self.owner = None
        self.readers = []
        self._pipes = {}
        self._pipe_closed = set()
        self._close_uncertain = False
        self._logs = {}
        self._log_closed = set()
        self._log_close_uncertain = False
        self._stdout = bytearray()
        self._stdout_failed = False
        self._stderr = bytearray()
        self._completed = None
        self._value = None
        self._result_decoded = False
        self._forced_cancel_observed_alive = False
        self._post_cleanup_attempted = False
        self._error_code = None
        self._message = ""
        self._exit_code = None
        self._cancel_committed = False
        self._admitted = False
        self._inner_exit_observed = False
        self._lease_released = lease_cleanup is None
        self.cleanup_error_code = None
        self.result = None
        self._worker_id = None

    @property
    def cleanup_complete(self):
        return self.result is not None and self.result.cleanup_complete is True

    def request_stop(self):
        # No owner lock, I/O, join or native status observation on the caller.
        self.stop_intent.set()
        owner = self.owner
        if owner is not None:
            owner.request_stop()

    def retry_cleanup(self):
        self.retry_intent.set()

    def _fail(self, code, message=""):
        if self._error_code is None:
            self._error_code, self._message = code, str(message or code)

    def _open_logs(self):
        if not self._launch_request.log_directory:
            return
        directory = Path(self._launch_request.log_directory)
        if self.request.stage == "attached-supervisor":
            self._logs["stdout"] = (directory / "supervisor.log").open("ab", buffering=0)
            self._logs["stderr"] = self._logs["stdout"]
        else:
            self._logs["stdout"] = (directory / "worker-events.jsonl").open("ab", buffering=0)
            self._logs["stderr"] = (directory / "worker-stderr.log").open("ab", buffering=0)

    def _take_pipes(self):
        if self.owner is None:
            return
        original = self.owner.process if self.platform.startswith("linux") else self.owner
        if original is not None:
            for name in ("stdin", "stdout", "stderr"):
                stream = getattr(original, name, None)
                if stream is not None:
                    self._pipes[name] = stream

    def _start(self):
        if self.stop_intent.is_set():
            return
        if self.prepare is not None:
            prepared = self.prepare(self.request)
            if (type(prepared) is not TrainingProcessRequest
                    or prepared.generation != self.request.generation or prepared.stage != self.request.stage
                    or prepared.command[0] != self.request.command[0] or prepared.cwd != self.request.cwd
                    or prepared.environment != self.request.environment
                    or prepared.timeout_seconds != self.request.timeout_seconds
                    or prepared.cleanup_seconds != self.request.cleanup_seconds
                    or prepared.output_mode != self.request.output_mode
                    or prepared.max_result_bytes != self.request.max_result_bytes
                    or prepared.activation_token != self.request.activation_token):
                raise RuntimeError("training_process_prepare_changed_identity")
            self._launch_request = prepared
        if self.stop_intent.is_set():
            return
        self._open_logs()
        self.owner = self.owner_factory()  # Publish inert owner before open.
        if self.stop_intent.is_set():
            self.owner.request_stop()
        kwargs = dict(cwd=self._launch_request.cwd, env=dict(self._launch_request.environment), stderr=subprocess.PIPE)
        if self.platform == "win32":
            def before_activate(_identity):
                if self.stop_intent.is_set():
                    raise RuntimeError("training_process_start_cancelled")
                return None
            kwargs["before_activate"] = before_activate
        try:
            self.owner.start(list(self._launch_request.command), **kwargs)
        finally:
            self._take_pipes()  # A post-spawn failure still owns the originals.
        for name in ("stdout", "stderr"):
            stream = self._pipes.get(name)
            if stream is not None:
                reader = _PipeReader(stream, name, self._chunks)
                self.readers.append(reader)  # Before thread.start can raise.
                reader.thread.start()
        if self.request.activation_token and not self.stop_intent.is_set():
            stream = self._pipes.get("stdin")
            if stream is None:
                raise RuntimeError("training_activation_pipe_missing")
            # A partial write can already admit the supervisor. Do not infer
            # PREPARING absence after a write failure or close the owned pipe.
            self._admitted = self.request.stage == "attached-supervisor"
            payload = (self.request.activation_token + "\n").encode("ascii")
            if stream.write(payload) != len(payload):
                raise RuntimeError("training_activation_pipe_failed")

    def _consume(self, channel, chunk):
        log = self._logs.get(channel)
        if log is not None:
            if log.write(chunk) != len(chunk):
                raise RuntimeError("training_log_write_failed")
        if channel == "stderr":
            self._stderr.extend(chunk)
            del self._stderr[:-MAX_STDERR_BYTES]
            return
        if self._stdout_failed or self.request.stage == "attached-supervisor":
            return
        try:
            result_mode = self.request.output_mode == "json_result"
            limit = self.request.max_result_bytes if result_mode else MAX_LINE_BYTES + 8192
            if len(self._stdout) + len(chunk) > limit:
                raise RuntimeError("training_result_oversized" if result_mode else "training_event_oversized")
            self._stdout.extend(chunk)
            if result_mode:
                return
            while True:
                newline = self._stdout.find(b"\n")
                if newline < 0:
                    if len(self._stdout) > MAX_LINE_BYTES:
                        raise RuntimeError("training_event_oversized")
                    return
                if newline > MAX_LINE_BYTES:
                    raise RuntimeError("training_event_oversized")
                line = bytes(self._stdout[:newline])
                del self._stdout[:newline + 1]
                if not line:
                    continue
                try:
                    event = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as error:
                    raise RuntimeError("training_event_invalid") from error
                if type(event) is not dict or type(event.get("event")) is not str:
                    raise RuntimeError("training_event_invalid")
                if event["event"] == "completed":
                    if self._completed is not None:
                        raise RuntimeError("training_event_duplicate_completion")
                    self._completed = event
                elif event["event"] == "error":
                    self._fail("training_worker_failed", str(event.get("message") or "ML worker failed"))
                else:
                    try:
                        self.events.put_nowait(event)
                    except Full as error:
                        raise RuntimeError("training_event_flood") from error
        except Exception:
            # Failed framing cannot retain an ever-growing tail during tree
            # cleanup. Readers keep draining into their finite queue until EOF.
            self._stdout_failed = True
            self._stdout.clear()
            raise

    def _drain(self):
        for _ in range(MAX_PENDING_EVENTS):
            try:
                channel, chunk = self._chunks.get_nowait()
            except Empty:
                break
            try:
                self._consume(channel, chunk)
            except Exception as error:
                self._fail("training_protocol_failed", str(error))
                if channel == "stdout":
                    self._stdout_failed = True
                    self._stdout.clear()
        for reader in self.readers:
            if reader.error:
                self._fail(reader.error)

    def _status(self):
        status = self.owner.poll_target_status()
        if status.error_code is not None:
            self._fail("training_target_status_failed", status.error_code)
        if status.exit_receipt is not None:
            self._exit_code = status.exit_receipt.returncode
            if self._exit_code != 0:
                self._fail("training_worker_failed", f"ML worker exited with code {self._exit_code}")
            return True
        if self.platform.startswith("linux") and self.owner.has_exited():
            self._fail("training_target_status_failed", "Target exit receipt is unavailable")
            return True
        return False

    def _watch(self):
        deadline = time.monotonic() + self.request.timeout_seconds
        while self.owner is not None:
            self._drain()
            if self.stop_intent.is_set() or self._error_code is not None:
                return
            if self._status():
                return
            if time.monotonic() >= deadline:
                self._fail("training_process_timeout")
                return
            self.stop_intent.wait(0.02)

    def _inner_ready(self):
        if not self._admitted:
            return True
        try:
            status = self.owner.poll_target_status()
            exited = status.exit_receipt is not None
            guardian_exited = False
            if status.error_code is not None:
                self._fail("training_target_status_failed", status.error_code)
            if self.platform.startswith("linux"):
                guardian_exited = self.owner.has_exited()
            self._inner_exit_observed = exited or guardian_exited
            if self.inner_guard is None:
                self.cleanup_error_code = "training_inner_cleanup_unknown"
                return False
            if (self.stop_intent.is_set() or self._error_code is not None) and not self._cancel_committed:
                if self.cancel_inner is None:
                    raise RuntimeError("training_inner_cancel_unavailable")
                # The domain callback is idempotent and may defer a PREPARING
                # command until the exact attempt has a supervisor lease.
                self._cancel_committed = self.cancel_inner() is True
            if self.inner_guard(supervisor_exited=exited, guardian_exited=guardian_exited,
                                target_identity=status.identity) is True:
                return True
            if self.platform == "win32" and exited:
                # The original outer atomic Job also contains nested Job
                # descendants. Its subsequent empty/finish proof covers a
                # crashed Windows supervisor without reopening the inner Job.
                if not self.stop_intent.is_set() and self._exit_code == 0:
                    self._fail("training_inner_cleanup_unconfirmed")
                return True
        except Exception as error:
            self.cleanup_error_code = "training_inner_cleanup_failed"
            self._fail("training_inner_observation_failed", str(error))
            return False
        self.cleanup_error_code = "training_inner_cleanup_unknown"
        return False

    def _close_logs(self):
        for stream in {id(value): value for value in self._logs.values()}.values():
            if id(stream) in self._log_closed:
                continue
            self._log_closed.add(id(stream))  # Never retry a numeric descriptor.
            try:
                stream.close()
            except Exception:
                self._log_close_uncertain = True
        return not self._log_close_uncertain

    def _close_linux_pipes(self):
        if not self.platform.startswith("linux"):
            return True  # Windows native owner has the only stdio close ledger.
        for name, stream in self._pipes.items():
            if name in self._pipe_closed:
                continue
            self._pipe_closed.add(name)
            try:
                stream.close()
            except Exception:
                self._close_uncertain = True
        return not self._close_uncertain

    def _decode_result(self):
        if self.request.output_mode != "json_result" or self._result_decoded or self._stdout_failed:
            return
        self._result_decoded = True
        if not self._stdout and self.stop_intent.is_set():
            return
        try:
            value = json.loads(bytes(self._stdout).decode("utf-8"))
            if type(value) is not dict:
                raise ValueError("ML worker result must be one JSON object")
            if not self.stop_intent.is_set():
                self._value = value
            self._stdout.clear()
        except (UnicodeDecodeError, ValueError) as error:
            if (self.stop_intent.is_set() and self._forced_cancel_observed_alive
                    and self._stdout and not self._stdout.endswith(b"\n")):
                return  # An incomplete final write cut by our observed stop.
            self._fail("training_result_invalid", str(error))

    def _cleanup(self):
        self.cleanup_error_code = None
        if not self._inner_ready():
            return False
        deadline = time.monotonic() + self.request.cleanup_seconds
        owner_ok = self.owner is None
        if self.owner is not None:
            # A signal failure on an already pruned group is not a cleanup
            # failure if the original owner subsequently proves release.
            try:
                before = self.owner.poll_target_status()
                if (before.error_code is not None
                        and not (self._forced_cancel_observed_alive and before.error_code == "target_status_unknown")):
                    self._fail("training_target_status_failed", before.error_code)
                if before.exit_receipt is not None:
                    self._exit_code = before.exit_receipt.returncode
                    if self._exit_code != 0 and not self._forced_cancel_observed_alive:
                        self._fail("training_worker_failed", f"ML worker exited with code {self._exit_code}")
                alive = before.identity is not None and before.error_code is None and before.exit_receipt is None
                if self.platform.startswith("linux"):
                    alive = alive and not self.owner.has_exited()
                self.owner.signal_stop()
                self._forced_cancel_observed_alive = self._forced_cancel_observed_alive or (self.stop_intent.is_set() and alive)
            except Exception:
                pass
        # First drain while the tree exits, before Windows closes its raw pipes.
        reader_deadline = min(deadline, time.monotonic() + self.request.cleanup_seconds / 2)
        while self.readers and time.monotonic() < reader_deadline:
            self._drain()
            if all(reader.done.is_set() for reader in self.readers):
                break
            time.sleep(0.005)
        if self.owner is not None:
            if self.platform.startswith("linux"):
                owner_ok = self.owner.finish(deadline=deadline) is True
            else:
                owner_ok = self.owner.finish(timeout=max(0.001, deadline - time.monotonic())) is True
        self._drain()
        readers_ok = True
        for reader in self.readers:
            if reader.thread.ident is None:
                continue  # A failed start that never created a native reader.
            reader.thread.join(max(0.0, deadline - time.monotonic()))
            readers_ok = readers_ok and not reader.thread.is_alive() and reader.done.is_set()
        if not owner_ok:
            self.cleanup_error_code = "training_tree_cleanup_incomplete"
            return False
        if not readers_ok:
            self.cleanup_error_code = "training_reader_cleanup_incomplete"
            return False
        # Reader errors from actual output are kept, even during cancellation.
        self._drain()
        pipes_closed = self._close_linux_pipes()
        logs_closed = self._close_logs()
        if not pipes_closed or not logs_closed:
            self.cleanup_error_code = "training_stdio_close_uncertain"
            return False
        if not self.stop_intent.is_set() and self.request.stage != "attached-supervisor" and self._exit_code != 0:
            self._fail("training_worker_failed", f"ML worker exited with code {self._exit_code}")
        self._decode_result()
        if (self.post_cleanup is not None and not self._post_cleanup_attempted
                and not self.stop_intent.is_set() and self._error_code is None):
            self._post_cleanup_attempted = True  # A failed publisher is not retried.
            try:
                self._value = self.post_cleanup(self._value)
            except Exception as error:
                self._fail("training_result_publication_failed", str(error))
        if not self._lease_released:
            try:
                result = self.lease_cleanup()
                if result is not True:
                    raise RuntimeError("Temporary resource cleanup was not proven")
                self._lease_released = True
            except Exception:
                self.cleanup_error_code = "training_lease_cleanup_incomplete"
                return False
        return True

    def run(self):
        self._worker_id = threading.get_ident()
        try:
            self._start()
            self._watch()
        except Exception as error:
            cancelled_start = self.stop_intent.is_set() and (
                str(error) == "training_process_start_cancelled"
                or getattr(error, "code", None) in {"scope_activation_cancelled", "windows_tree_activation_cancelled"}
            )
            if not cancelled_start:
                self._fail("training_process_failed", str(error))
        # Inner cleanup during normal cancel must progress while the supervisor
        # is still alive. Observation polling is bounded; a crashed/unknown
        # inner tree parks and requires an explicit cleanup retry.
        if self._admitted:
            until = time.monotonic() + self.request.timeout_seconds
            while not self._inner_ready():
                if self._inner_exit_observed or self._error_code is not None or time.monotonic() >= until:
                    break
                self._drain()
                time.sleep(0.02)
        while True:
            try:
                complete = self._cleanup()
            except Exception as error:
                self.cleanup_error_code = "training_cleanup_failed"
                self._fail("training_cleanup_failed", str(error))
                complete = False
            if complete:
                break
            self.retry_intent.wait()
            self.retry_intent.clear()
            if self.inner_guard is not None:
                self.inner_guard.reset_probe()
        cancelled = self.stop_intent.is_set()
        if self.request.stage != "attached-supervisor" and not cancelled:
            if self._stdout:
                self._fail("training_event_truncated")
            if self._exit_code != 0 or (self.request.output_mode == "json_events" and self._completed is None):
                self._fail("training_worker_failed", f"ML worker exited with code {self._exit_code}")
        self.result = TrainingProcessResult(
            self.request, self._exit_code, cancelled, self._error_code, self._message,
            self._completed, self._stderr.decode("utf-8", errors="replace"), True,
            self._value,
        )


__all__ = ["TrainingProcessRequest", "TrainingProcessResult", "TrainingProcessWorker"]
