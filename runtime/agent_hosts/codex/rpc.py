"""Bounded stdio JSON-RPC transport for the locally installed Codex app-server.

No wire payload or stderr is logged: both may contain credentials or user data.
The server owns authentication; Screph never reads its credential store.
"""

from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from .errors import CodexCancelledError, CodexError, CodexTimeoutError
from .rpc_pipes import IO_INTERVAL, MAX_FRAME_BYTES, LinuxRpcPipes, WindowsRpcPipes


@dataclass(frozen=True)
class CodexRpcCleanupReceipt:
    complete: bool
    containment: str
    process_tree_cleanup: str
    leader_reaped: bool
    pipes_closed: bool
    reader_stopped: bool
    issue_codes: tuple[str, ...] = ()


class CodexRpcClient:
    def __init__(self, command: list[str], *, cwd: str, env: dict[str, str],
                 server_requests: bool = False) -> None:
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, queue.Queue] = {}
        self._response_callbacks: dict[int, Callable] = {}
        self._listeners: set[queue.Queue] = set()
        self._observers: list[Callable[[str, dict], None]] = []
        self._failure: CodexError | None = None
        self._server_requests = server_requests
        self._close_lock = threading.Lock()
        self._stop_io = threading.Event()
        self._process = None
        self._reader = None
        self._linux_owner = None
        self._linux_owner_ready = False
        self._pipes = None
        self._process_job = None
        self._job_close_attempted = False
        self._job_closed = True
        self._leader_reaped = False
        self._pipe_close_attempted: set[str] = set()
        self._closed_pipes: set[str] = set()
        self._close_issues: set[str] = set()
        self._sticky_close_issues: set[str] = set()
        self._containment = "direct_child"
        self._tree_cleanup = "not_started"
        self._cleanup_receipt = CodexRpcCleanupReceipt(False, self._containment, self._tree_cleanup,
                                                      False, False, True)
        try:
            if sys.platform == "linux":
                # The selected CLI's sandbox can create a new SID. Only the
                # owned cgroup scope covers those ordinary native descendants.
                from screph_process.linux_scope import LinuxScopeProcessOwner
                self._containment = "linux_cgroup_v2_scope"
                self._linux_owner = LinuxScopeProcessOwner()
                self._linux_owner.start(command, cwd=cwd, env=env)
                self._process = self._linux_owner.process
                self._pipes = LinuxRpcPipes(self._process)
                self._linux_owner_ready = True
            else:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                if server_requests and os.name == "nt":
                    from screph_process.windows_job import WindowsJob, WINDOWS_CREATE_SUSPENDED
                    self._process_job = WindowsJob()
                    self._containment = "windows_job"
                    self._job_closed = False
                    flags |= WINDOWS_CREATE_SUSPENDED
                self._process = subprocess.Popen(
                    command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=flags, bufsize=0,
                )
                if self._process_job:
                    self._process_job.assign_and_resume(int(self._process._handle), self._process.pid)
                if os.name == "nt":
                    self._pipes = WindowsRpcPipes(self._process)
        except (OSError, RuntimeError) as exc:
            if self._linux_owner is not None:
                self._process = self._linux_owner.process
            code = ("runtime_ownership_unconfirmed" if self._process is not None else "runtime_containment_unavailable"
                    ) if sys.platform == "linux" else "runtime_unavailable"
            failure = CodexError("Cannot start the owned Codex app-server.", code=code, dispatched=False)
            if self._process is None:
                self._close_job()
                raise failure from exc
            # After spawn the service must retain this owner if cleanup cannot
            # be proved. It receives the failure before initialize is sent.
            self._failure = failure
            self._stop_io.set()
            self._cleanup_receipt = CodexRpcCleanupReceipt(False, self._containment, "ownership_unconfirmed",
                                                          False, False, True)
            return
        self._cleanup_receipt = CodexRpcCleanupReceipt(False, self._containment, "running", False, False, True)
        try:
            self._reader = threading.Thread(target=self._read, name="screph-codex-rpc", daemon=True)
            self._reader.start()
        except (OSError, RuntimeError):
            self._failure = CodexError("Cannot start Codex stdio reader.", code="runtime_unavailable", dispatched=False)
            self._stop_io.set()

    @property
    def in_use(self) -> bool:
        with self._lock:
            return bool(self._pending or self._listeners)

    @property
    def running(self) -> bool:
        if self._failure is not None or self._stop_io.is_set() or self._process is None:
            return False
        if self._linux_owner is not None:
            if not self._linux_owner_ready:
                return False
            try:
                return not self._linux_owner.has_exited()
            except (OSError, RuntimeError):
                self._fail(CodexError("Codex process ownership could not be observed.",
                                      code="runtime_ownership_unconfirmed"))
                return False
        return self._process.poll() is None

    @property
    def cleanup_receipt(self) -> CodexRpcCleanupReceipt:
        with self._lock:
            return self._cleanup_receipt

    @property
    def cleanup_complete(self) -> bool:
        return self.cleanup_receipt.complete

    def observe(self, callback: Callable[[str, dict], None]) -> None:
        with self._lock:
            self._observers.append(callback)

    def unobserve(self, callback: Callable[[str, dict], None]) -> None:
        with self._lock:
            if callback in self._observers:
                self._observers.remove(callback)

    @property
    def pid(self) -> int:
        return self._process.pid

    @contextmanager
    def events(self):
        events: queue.Queue = queue.Queue(maxsize=2048)
        with self._lock:
            self._listeners.add(events)
        try:
            yield events
        finally:
            with self._lock:
                self._listeners.discard(events)

    def request(self, method: str, params: dict | None = None, *, timeout: float = 15,
                cancelled: Callable[[], bool] | None = None, on_response=None) -> dict:
        """Observe even late replies; ``None`` proves rejection before dispatch."""
        try:
            deadline = self._deadline(timeout)
            if cancelled and cancelled():
                error = CodexCancelledError()
                error.dispatched = False
                raise error
        except BaseException:
            if on_response is not None:
                on_response(None)
            raise
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            response: queue.Queue = queue.Queue(maxsize=1)
            self._pending[request_id] = response
            if on_response is not None:
                if len(self._response_callbacks) >= 128:
                    self._pending.pop(request_id, None)
                    # Call outside the transport lock: host callbacks take the
                    # ownership lock also used by notification routing.
                    capacity_error = True
                else:
                    capacity_error = False
                    self._response_callbacks[request_id] = on_response
        if on_response is not None and capacity_error:
            on_response(None)
            raise CodexError("Too many unresolved Codex requests", code="host_busy", dispatched=False)
        try:
            self._send({"id": request_id, "method": method, "params": params or {}},
                       deadline=deadline, cancelled=cancelled)
            while True:
                if cancelled and cancelled():
                    raise CodexCancelledError()
                if self._failure:
                    raise self._failure
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise CodexTimeoutError(f"Codex request timed out: {method}")
                try:
                    message = response.get(timeout=min(remaining, 0.1))
                except queue.Empty:
                    continue
                if "error" in message:
                    # Never propagate a provider-supplied error body into logs.
                    error = message["error"]
                    if not isinstance(error, dict) or not isinstance(error.get("code"), int):
                        raise CodexError("Invalid Codex RPC error.", code="protocol_error")
                    raise CodexError(f"Codex rejected {method} (RPC {error['code']}).",
                                   code="codex_rpc_error")
                result = message.get("result")
                if not isinstance(result, dict):
                    raise CodexError("Invalid Codex RPC result.", code="protocol_error")
                return result
        except CodexError as exc:
            if not exc.dispatched:
                with self._lock:
                    callback = self._response_callbacks.pop(request_id, None)
                if callback is not None:
                    callback(None)
            raise
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({"method": method, **({"params": params} if params is not None else {})})

    def respond(self, request_id, result: dict) -> None:
        if not self._server_requests:
            raise ValueError("This Codex client cannot grant tool permissions")
        self._send({"id": request_id, "result": result})

    def reject(self, request_id, *, code: int = -32601) -> None:
        self._send({"id": request_id, "error": {
            "code": code, "message": "Method is not available on this connection.",
        }})

    @staticmethod
    def _deadline(timeout: float) -> float:
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Codex timeout must be finite and non-negative")
        return time.monotonic() + timeout

    def _send(self, message: dict, *, deadline=None, cancelled=None) -> None:
        try:
            encoded = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        except (TypeError, ValueError, UnicodeError) as exc:
            raise CodexError("Invalid Codex request.", code="invalid_request", dispatched=False) from exc
        if len(encoded) > MAX_FRAME_BYTES:
            raise CodexError("Codex request is too large.", code="request_too_large", dispatched=False)
        deadline = self._deadline(2.0) if deadline is None else deadline
        while True:
            try:
                cancellation_requested = cancelled is not None and cancelled()
            except Exception as exc:
                raise CodexError("Codex cancellation check failed.", code="cancelled", dispatched=False) from exc
            if cancellation_requested:
                error = CodexCancelledError()
                error.dispatched = False
                raise error
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                error = CodexTimeoutError("Codex request could not be sent before its deadline")
                error.dispatched = False
                raise error
            if self._write_lock.acquire(timeout=min(IO_INTERVAL, remaining)):
                break
        failure = None
        try:
            if not self.running or self._process.stdin is None:
                raise CodexError("Codex app-server is unavailable.",
                                 code=self._failure.code if self._failure else "runtime_disconnected", dispatched=False)
            try:
                if self._pipes is not None:
                    self._pipes.send(encoded, deadline=deadline, cancelled=cancelled, stopped=self._stop_io)
                else:
                    self._process.stdin.write(encoded)
                    self._process.stdin.flush()
            except (OSError, ValueError) as exc:
                raise CodexError("Codex disconnected.", code="runtime_disconnected") from exc
        except CodexError as exc:
            failure = exc
            raise
        finally:
            poison = (self._pipes is not None and failure is not None
                      and (failure.dispatched or failure.code == "runtime_disconnected"))
            if poison:
                # Close admission before another writer can acquire the lock.
                # Notify observers only after release: they may re-enter RPC.
                self._stop_io.set()
            self._write_lock.release()
            if poison:
                # An interrupted partial JSON frame cannot be resumed by a
                # different writer. Its outcome remains unknown to its lease.
                self._fail(CodexError("Codex stdio write did not complete.", code="runtime_disconnected"))

    def _frames(self):
        if self._pipes is not None:
            has_exited = (self._linux_owner.has_exited if self._linux_owner is not None
                          else lambda: self._process.poll() is not None)
            yield from self._pipes.frames(self._stop_io, has_exited)
            return
        assert self._process.stdout is not None
        while not self._stop_io.is_set():
            line = self._process.stdout.readline(MAX_FRAME_BYTES + 1)
            if not line:
                return
            if len(line) > MAX_FRAME_BYTES or not line.endswith(b"\n"):
                raise ValueError("oversized frame")
            yield line

    def _read(self) -> None:
        try:
            for line in self._frames():
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("invalid frame")
                if "method" not in message:
                    with self._lock:
                        pending = self._pending.get(message.get("id"))
                        callback = self._response_callbacks.pop(message.get("id"), None)
                    if callback is not None:
                        # Admission ownership must survive a cancelled/timed-out
                        # waiter. A late reply identifies work for scoped cleanup.
                        callback(message)
                    if pending is not None:
                        pending.put_nowait(message)
                    continue
                method = message["method"]
                params = message.get("params") or {}
                if not isinstance(method, str) or not isinstance(params, dict):
                    raise ValueError("invalid notification")
                if "id" in message:
                    if self._server_requests:
                        # The coding owner must answer explicitly. Never block this
                        # reader while a user considers a permission request.
                        params = {"request_id": message["id"], "method": method, "params": params}
                        method = "screph/serverRequest"
                    else:
                        self._send({"id": message["id"], "error": {
                            "code": -32601, "message": "Method is not available on this connection.",
                        }})
                        method = "screph/toolRejected"
                with self._lock:
                    observers = tuple(self._observers)
                    listeners = tuple(self._listeners)
                for observer in observers:
                    observer(method, params)
                for listener in listeners:
                    try:
                        listener.put_nowait((method, params))
                    except queue.Full:
                        # A slow observer is a local subscription failure, not
                        # permission to kill every conversation on the server.
                        with self._lock:
                            self._listeners.discard(listener)
                        while True:
                            try:
                                listener.get_nowait()
                            except queue.Empty:
                                break
                        listener.put_nowait(("screph/overflow", {"code": "subscriber_overflow"}))
        except (ValueError, OSError, queue.Full, TypeError, KeyError, CodexError):
            self._fail(CodexError("Invalid or excessive Codex protocol traffic.", code="protocol_error"))
        finally:
            self._fail(CodexError("Codex disconnected.", code="runtime_disconnected"))

    def _fail(self, failure: CodexError) -> None:
        with self._lock:
            if self._failure is not None:
                return
            self._failure = failure
            self._stop_io.set()
            observers = tuple(self._observers)
        if self._linux_owner is not None:
            try:
                self._linux_owner.signal_stop()
            except Exception:
                self._issue("scope_signal_failed")
        elif self._process is not None:
            try:
                if self._process.poll() is None:
                    self._process.terminate()
            except OSError:
                self._issue("leader_signal_failed")
        for observer in observers:
            try:
                observer("screph/disconnected", {"code": failure.code})
            except Exception:
                self.unobserve(observer)

    def _issue(self, code: str, *, sticky=False) -> None:
        with self._lock:
            self._close_issues.add(code)
            if sticky:
                self._sticky_close_issues.add(code)

    def _close_job(self) -> None:
        if self._process_job is None or self._job_close_attempted:
            return
        self._job_close_attempted = True
        try:
            self._process_job.close()
            self._job_closed = True
            self._process_job = None
        except Exception:
            # Close failure can leave a handle's state ambiguous. Retain the
            # object and receipt, but never close this handle a second time.
            self._issue("job_close_failed", sticky=True)

    def _finish_direct_process(self, deadline):
        self._close_job()
        if self._leader_reaped:
            return
        try:
            remaining = max(0.0, deadline - time.monotonic())
            self._process.wait(timeout=min(.2, remaining))
            self._leader_reaped = True
        except subprocess.TimeoutExpired:
            try:
                self._process.kill()
                self._process.wait(timeout=max(0.0, deadline - time.monotonic()))
                self._leader_reaped = True
            except (OSError, subprocess.TimeoutExpired):
                self._issue("leader_exit_unconfirmed")
        except OSError:
            self._issue("leader_exit_unconfirmed")
        if self._leader_reaped and self._job_closed:
            self._tree_cleanup = "job_closed" if self._containment == "windows_job" else "child_reaped"

    def _close_pipes(self):
        for name in ("stdin", "stdout"):
            pipe = getattr(self._process, name)
            if pipe is None:
                self._closed_pipes.add(name)
            elif name not in self._pipe_close_attempted:
                self._pipe_close_attempted.add(name)
                try:
                    pipe.close()
                    self._closed_pipes.add(name)
                except Exception:
                    self._issue(name + "_close_failed", sticky=True)

    def close(self, *, timeout: float = 2.0) -> bool:
        """Retain an incomplete owner; only a verified receipt permits reuse."""
        deadline = self._deadline(timeout)
        if self.cleanup_complete:
            return True
        if not self._close_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            self._issue("cleanup_in_progress")
            return False
        try:
            self._fail(CodexError("Codex connection closed.", code="runtime_disconnected"))
            if self._linux_owner is not None:
                try:
                    scope_complete = self._linux_owner.finish(deadline=deadline)
                except Exception:
                    scope_complete = False
                    self._issue("scope_cleanup_failed")
                self._leader_reaped = self._linux_owner.leader_reaped
                self._tree_cleanup = self._linux_owner.cleanup_status
                for code in self._linux_owner.issue_codes:
                    self._issue(code)
            else:
                self._finish_direct_process(deadline)
            reader_stopped = self._reader is None or not self._reader.is_alive()
            if not reader_stopped and threading.current_thread() is not self._reader:
                self._reader.join(timeout=max(0.0, deadline - time.monotonic()))
                reader_stopped = not self._reader.is_alive()
            if not reader_stopped:
                self._issue("reader_not_stopped")
            if reader_stopped and self._write_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
                try:
                    self._close_pipes()
                finally:
                    self._write_lock.release()
            elif reader_stopped:
                self._issue("writer_not_stopped")
            pipes_closed = self._closed_pipes == {"stdin", "stdout"}
            owner_complete = (scope_complete is True and self._linux_owner.released if self._linux_owner is not None
                              else self._leader_reaped and self._job_closed)
            with self._lock:
                self._cleanup_receipt = CodexRpcCleanupReceipt(
                    owner_complete and pipes_closed and reader_stopped and not self._sticky_close_issues,
                    self._containment, self._tree_cleanup, self._leader_reaped, pipes_closed, reader_stopped,
                    tuple(sorted(self._close_issues)),
                )
            return self.cleanup_complete
        finally:
            self._close_lock.release()
