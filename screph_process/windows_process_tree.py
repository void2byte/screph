"""One inert Windows atomic Job owner, independent of Qt and domain runtimes.

Callbacks and native operations run on the launch/cleanup worker. Stop intent
is nonblocking. Cleanup proves this tree and its owned resources only; external
stdout/stderr readers require a separate join/lease gate in their consumer.
"""
from __future__ import annotations

import inspect
import io
import math
import ntpath
import subprocess
import sys
import threading
import time
import uuid

from .windows_process_tree_contracts import (
    WindowsProcessBirth, WindowsProcessTreeError, WindowsProcessTreeExitReceipt,
    WindowsProcessTreeIdentity, WindowsProcessTreeTargetStatus, _nonce,
)


MAX_WINDOWS_TREE_TIMEOUT = 150.0


def _deadline(timeout):
    if (type(timeout) not in {int, float} or not math.isfinite(timeout)
            or not 0 < timeout <= MAX_WINDOWS_TREE_TIMEOUT):
        raise WindowsProcessTreeError("windows_tree_timeout_invalid")
    return time.monotonic() + timeout


def _check(deadline):
    if time.monotonic() >= deadline:
        raise WindowsProcessTreeError("windows_tree_timeout")


def _checked(deadline, operation, *args, **kwargs):
    _check(deadline)
    result = operation(*args, **kwargs)
    _check(deadline)
    return result


def _absolute(path):
    # A leading slash without a drive/share still depends on the process's
    # current drive on Windows. Selected executable and cwd must be explicit.
    return ntpath.isabs(path) and bool(ntpath.splitdrive(path)[0])


def _validate(command, cwd, env, stderr, launch_nonce, callback):
    if (type(command) not in {list, tuple} or not 1 <= len(command) <= 256
            or any(type(value) is not str or not value or "\x00" in value for value in command)
            or not _absolute(command[0]) or len(subprocess.list2cmdline(command)) >= 32767):
        raise WindowsProcessTreeError("windows_tree_command_invalid")
    if type(cwd) is not str or not _absolute(cwd) or not cwd or "\x00" in cwd or len(cwd) >= 32767:
        raise WindowsProcessTreeError("windows_tree_cwd_invalid")
    if env is not None:
        if type(env) is not dict or len(env) > 4096:
            raise WindowsProcessTreeError("windows_tree_env_invalid")
        keys = set()
        total = 1
        for key, value in env.items():
            # Windows hidden environment names may start with '=' (e.g. '=C:'
            # or the '=::' entry inherited by Qt). Match CPython's Win32 rule:
            # only an '=' after the first character is an invalid separator.
            if (type(key) is not str or type(value) is not str or not key
                    or "\x00" in key or "\x00" in value or "=" in key[1:]
                    or key.casefold() in keys or len(key) + len(value) > 32767):
                raise WindowsProcessTreeError("windows_tree_env_invalid")
            keys.add(key.casefold())
            total += len(key) + len(value) + 2
        if total > 524288:
            raise WindowsProcessTreeError("windows_tree_env_invalid")
    if type(stderr) is int:
        if stderr not in {subprocess.PIPE, subprocess.DEVNULL}:
            raise WindowsProcessTreeError("windows_tree_stderr_invalid")
    elif not isinstance(stderr, (io.RawIOBase, io.BufferedIOBase)) or stderr.closed or not stderr.writable():
        raise WindowsProcessTreeError("windows_tree_stderr_invalid")
    if launch_nonce is not None and not _nonce(launch_nonce):
        raise WindowsProcessTreeError("windows_tree_nonce_invalid")
    if callback is not None and (not callable(callback) or inspect.iscoroutinefunction(callback)):
        raise WindowsProcessTreeError("windows_tree_callback_invalid")


class WindowsProcessTreeOwner:
    def __init__(self, *, native=None, job_factory=None):
        self._native = native
        self._job_factory = job_factory
        self._lock = threading.RLock()
        self._activation_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._started = False
        self._released = False
        self._resources = None
        self._job = None
        self._root_exited = False
        self._terminated = False
        self._target_status = WindowsProcessTreeTargetStatus()
        self._error_code = None
        self._cleanup_error_code = None
        self._launch_phase = "not_started"
        self._launch_started = self._launch_finished = self._launch_deadline = None

    @property
    def target_status(self):
        return self._target_status

    @property
    def error_code(self):
        return self._error_code

    @property
    def cleanup_error_code(self):
        return self._cleanup_error_code

    @property
    def cleanup_complete(self):
        return self._released

    @property
    def released(self):
        return self._released

    @property
    def cleanup_status(self):
        if self._released:
            return "released" if self._started else "not_started"
        if self._cleanup_error_code is not None:
            return "cleanup_incomplete"
        return "stop_requested" if self._stop_requested.is_set() else ("running" if self._started else "not_started")

    @property
    def launch_diagnostic(self):
        """Cached original identity and phase; no native access or lock wait."""
        start = self._launch_started
        end = self._launch_finished
        identity = self._target_status.identity
        resources = self._resources
        return {"phase": self._launch_phase,
                "elapsed_s": None if start is None else (time.monotonic() if end is None else end) - start,
                "timeout_s": None if start is None else self._launch_deadline - start,
                "error_code": self._error_code,
                "birth": None if identity is None else identity.birth.to_document(),
                "created_pid_unconfirmed": (getattr(resources, "process_id", None)
                                             if identity is None else None)}

    @property
    def stdin(self):
        return None if self._resources is None else self._resources.stdin

    @property
    def stdout(self):
        return None if self._resources is None else self._resources.stdout

    @property
    def stderr(self):
        return None if self._resources is None else self._resources.stderr

    def _adapters(self):
        if self._native is None:
            if sys.platform != "win32":
                raise WindowsProcessTreeError("windows_tree_platform_unsupported")
            from .windows_process_tree_native import WindowsProcessTreeNative
            self._native = WindowsProcessTreeNative()
        if self._job_factory is None:
            from .windows_job import WindowsJob
            self._job_factory = lambda: WindowsJob(defer_creation=True)

    def start(self, command, *, cwd, env=None, stderr=subprocess.PIPE, launch_nonce=None,
              before_activate=None, timeout=5.0):
        started = time.monotonic()
        deadline = _deadline(timeout)
        with self._lock:
            if self._started or self._released:
                raise WindowsProcessTreeError("windows_tree_already_started")
            self._started = True
            self._launch_started, self._launch_deadline = started, deadline
            self._launch_phase = "validate"
            stage = "windows_tree_native_unavailable"
            try:
                _validate(command, cwd, env, stderr, launch_nonce, before_activate)
                _check(deadline)
                if self._stop_requested.is_set():
                    raise WindowsProcessTreeError("windows_tree_activation_cancelled")
                self._launch_phase = "adapters"
                self._adapters()
                self._resources = self._native.new_resources()
                stage = "windows_tree_job_create_failed"
                self._launch_phase = "job_create"
                # Publish the inert Job object before open() can allocate it.
                self._job = self._job_factory()
                _checked(deadline, self._job.open)
                job_token = uuid.uuid4().hex
                launch_nonce = uuid.uuid4().hex if launch_nonce is None else launch_nonce
                stage = "windows_tree_process_create_failed"
                self._launch_phase = "process_create"
                # Every native acquisition publishes into the retained ledger.
                _checked(deadline, self._native.create, self._resources, self._job.original_handle,
                         list(command), cwd, env, stderr, deadline)
                stage = "windows_tree_birth_unconfirmed"
                self._launch_phase = "birth"
                raw_birth = _checked(deadline, self._native.process_birth, self._resources.process_handle)
                if type(raw_birth) is not WindowsProcessBirth or raw_birth.pid != self._resources.process_id:
                    raise WindowsProcessTreeError(stage)
                identity = WindowsProcessTreeIdentity(raw_birth, launch_nonce, job_token)
                self._target_status = WindowsProcessTreeTargetStatus(identity)
                stage = "windows_tree_job_unconfirmed"
                self._launch_phase = "job_confirm"
                if (_checked(deadline, self._native.is_in_job, self._resources.process_handle,
                             self._job.original_handle) is not True
                        or _checked(deadline, self._job.is_empty) is not False):
                    raise WindowsProcessTreeError(stage)
                if before_activate is not None:
                    if self._stop_requested.is_set():
                        raise WindowsProcessTreeError("windows_tree_activation_cancelled")
                    stage = "windows_tree_callback_failed"
                    self._launch_phase = "before_activate"
                    value = before_activate(identity)
                    if value is not None:
                        if inspect.iscoroutine(value):
                            value.close()
                        raise WindowsProcessTreeError("windows_tree_callback_unconfirmed")
                    _check(deadline)
                with self._activation_lock:
                    if self._stop_requested.is_set():
                        raise WindowsProcessTreeError("windows_tree_activation_cancelled")
                    # Activation is admitted before stop or refused after it.
                    # No callback/native I/O is performed under this small lock.
                stage = "windows_tree_resume_failed"
                self._launch_phase = "resume"
                _checked(deadline, self._native.resume, self._resources.thread_handle)
                self._launch_phase = "active"
            except BaseException as error:
                code = error.code if isinstance(error, WindowsProcessTreeError) else stage
                if self._error_code is None:
                    self._error_code = code
                # No cleanup exception can replace the original launch error.
                # Caller retains this owner and explicitly drives finish().
                if isinstance(error, WindowsProcessTreeError):
                    raise
                raise WindowsProcessTreeError(code) from error
            finally:
                self._launch_finished = time.monotonic()

    def _refresh(self):
        if self._resources is None or self._resources.process_handle is None:
            return
        status = self._target_status
        if status.exit_receipt is not None:
            return
        try:
            code = self._native.observe_exit(self._resources.process_handle)
            if code is None:
                return
            if type(code) is not int or not 0 <= code <= 0xffffffff:
                raise WindowsProcessTreeError("windows_tree_target_status_failed")
            self._root_exited = True
            if status.identity is None or self._native.process_birth(self._resources.process_handle) != status.identity.birth:
                raise WindowsProcessTreeError("windows_tree_birth_unconfirmed")
            receipt = WindowsProcessTreeExitReceipt(status.identity, code)
            self._target_status = WindowsProcessTreeTargetStatus(status.identity, receipt, status.error_code)
        except Exception:
            self._target_status = WindowsProcessTreeTargetStatus(status.identity, status.exit_receipt,
                                                               "windows_tree_target_status_failed")
            if self._error_code is None:
                self._error_code = "windows_tree_target_status_failed"

    def poll_target_status(self):
        """Try-lock, zero-wait native poll on the worker; cache reads are inert."""
        if self._lock.acquire(blocking=False):
            try:
                self._refresh()
            finally:
                self._lock.release()
        return self._target_status

    def request_stop(self):
        """Nonblocking intent only; no native calls or joins."""
        with self._activation_lock:
            self._stop_requested.set()

    def signal_stop(self):
        """Worker-only native stop; an active start still sees stop intent."""
        self.request_stop()
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._refresh()
            if self._job is not None and self._job.is_open and not self._terminated:
                try:
                    self._job.terminate(1)
                    self._terminated = True
                except Exception as error:
                    self._cleanup_error_code = "windows_tree_job_terminate_failed"
                    raise WindowsProcessTreeError(self._cleanup_error_code) from error
        finally:
            self._lock.release()

    def finish(self, *, timeout):
        """Stop, prove original root/tree exit, then release owned resources.

        False retains outstanding resources for explicit retry. A successful
        tree cleanup does not erase a primary launch/target error or prove an
        external reader has finished. Native kernel calls can overrun budget.
        """
        self.request_stop()
        try:
            deadline = _deadline(timeout)
        except WindowsProcessTreeError as error:
            self._cleanup_error_code = error.code
            return False
        if not self._lock.acquire(timeout=max(0.0, deadline-time.monotonic())):
            self._cleanup_error_code = "windows_tree_owner_busy"
            return False
        try:
            if self._released:
                return True
            _check(deadline)
            self._cleanup_error_code = None
            self._refresh()  # Preserve exit0 before terminating descendants.
            resources = self._resources
            if resources is None or resources.process_handle is None:
                self._root_exited = True
            job = self._job
            if job is not None and job.is_open:
                if not self._terminated:
                    try:
                        _check(deadline)
                        job.terminate(1)
                        self._terminated = True
                        _check(deadline)
                    except Exception as error:
                        raise WindowsProcessTreeError("windows_tree_job_terminate_failed") from error
                while True:
                    _check(deadline)
                    self._refresh()
                    empty = _checked(deadline, job.is_empty)
                    if type(empty) is not bool:
                        raise WindowsProcessTreeError("windows_tree_job_unconfirmed")
                    if self._root_exited and empty:
                        break
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise WindowsProcessTreeError("windows_tree_cleanup_timeout")
                    if not self._root_exited and resources is not None and resources.process_handle is not None:
                        _checked(deadline, self._native.wait_exit, resources.process_handle, min(.02, remaining))
                    else:
                        time.sleep(min(.005, remaining))
            elif not self._root_exited:
                raise WindowsProcessTreeError("windows_tree_job_unconfirmed")
            if resources is not None:
                _checked(deadline, self._native.close_resources, resources, deadline)
                if self._native.resources_empty(resources) is not True:
                    raise WindowsProcessTreeError("windows_tree_cleanup_unconfirmed")
            if job is not None:
                try:
                    job.close()
                    self._job = None
                    _check(deadline)
                except Exception as error:
                    raise WindowsProcessTreeError("windows_tree_job_close_failed") from error
            _check(deadline)
            self._released = True
            return True
        except Exception as error:
            self._cleanup_error_code = (error.code if isinstance(error, WindowsProcessTreeError)
                                        else "windows_tree_cleanup_unconfirmed")
            if self._cleanup_error_code == "windows_tree_timeout":
                self._cleanup_error_code = "windows_tree_cleanup_timeout"
            return False
        finally:
            self._lock.release()


__all__ = ["WindowsProcessTreeOwner", "WindowsProcessTreeError", "WindowsProcessBirth",
           "WindowsProcessTreeIdentity", "WindowsProcessTreeExitReceipt", "WindowsProcessTreeTargetStatus"]
