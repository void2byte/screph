"""Bounded installation commands, owned by their original platform tree.

This leaf has no Qt or ML dependency. Its constructor acquires nothing. All
native calls and pipe reads happen on the installation worker; GUI stop/retry
ports only set intent. A result with incomplete cleanup is not a receipt.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


class InstallProcessError(RuntimeError):
    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class InstallProcessResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    cancelled: bool
    error_code: str | None
    cleanup_complete: bool


def _owner(platform):
    if platform == "win32":
        from screph_process.windows_process_tree import WindowsProcessTreeOwner
        return WindowsProcessTreeOwner()
    if platform.startswith("linux"):
        from screph_process.linux_scope import LinuxScopeProcessOwner
        return LinuxScopeProcessOwner()
    raise InstallProcessError("install_platform_unsupported")


def _read_pipe(stream, budget, platform):
    if platform != "win32":
        try:
            return os.read(stream.fileno(), budget)
        except BlockingIOError:
            return None
    # Read only the bytes already present in this original pipe. Fixed DWORD
    # widths also keep the ABI inert and inspectable on non-Windows hosts.
    import ctypes
    import msvcrt
    handle = msvcrt.get_osfhandle(stream.fileno())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    peek = kernel.PeekNamedPipe
    peek.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                     ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    peek.restype = ctypes.c_int32
    available = ctypes.c_uint32()
    if not peek(handle, None, 0, None, ctypes.byref(available), None):
        code = ctypes.get_last_error()
        if code in {109, 232}:  # BROKEN_PIPE / NO_DATA after writer exit.
            return b""
        raise OSError(code, "Original installation pipe is unavailable")
    if available.value == 0:
        return None
    return os.read(stream.fileno(), min(budget, available.value))


class InstallProcess:
    def __init__(self, command, *, cwd, env=None, timeout=900.0,
                 max_stdout_bytes=8 * 1024 * 1024, max_stderr_bytes=8192,
                 max_output_bytes=32 * 1024 * 1024, cleanup_seconds=2.0,
                 owner_factory=None, pipe_read=None, platform=None):
        if (type(command) not in {tuple, list} or not command
                or any(type(part) is not str or not part or "\0" in part for part in command)
                or not Path(command[0]).is_absolute()):
            raise InstallProcessError("install_command_invalid")
        if not Path(cwd).is_absolute():
            raise InstallProcessError("install_cwd_invalid")
        for value, maximum in ((timeout, 3600), (cleanup_seconds, 30)):
            if type(value) not in {int, float} or not math.isfinite(value) or not 0 < value <= maximum:
                raise InstallProcessError("install_budget_invalid")
        for value in (max_stdout_bytes, max_stderr_bytes, max_output_bytes):
            if type(value) is not int or not 1 <= value <= 64 * 1024 * 1024:
                raise InstallProcessError("install_budget_invalid")
        self.command = tuple(command)
        self.cwd = os.fspath(cwd)
        self.env = None if env is None else dict(env)
        self.timeout = float(timeout)
        self.cleanup_seconds = float(cleanup_seconds)
        self.platform = sys.platform if platform is None else platform
        self._owner_factory = owner_factory or (lambda: _owner(self.platform))
        self._pipe_read = pipe_read or _read_pipe
        self._native_pipe_read = pipe_read is None
        self._limits = (max_stdout_bytes, max_stderr_bytes, max_output_bytes)
        self._stop = threading.Event()
        self._owner = None
        self._streams = {}
        self._eof = set()
        self._closed = set()
        self._close_uncertain = False
        self._stdout = bytearray()
        self._stderr = bytearray()
        self._output_bytes = 0
        self._returncode = None
        self._error_code = None
        self._cleanup_error_code = None
        self._cleanup_complete = False
        self._forced_observed_alive = False
        self._entered = False
        self._worker_id = None

    @property
    def cleanup_complete(self):
        return self._cleanup_complete

    @property
    def cleanup_error_code(self):
        return self._cleanup_error_code

    @property
    def error_code(self):
        return self._error_code

    @property
    def forced_cancel_observed_alive(self):
        return self._forced_observed_alive

    def request_stop(self):
        self._stop.set()
        owner = self._owner
        if owner is not None:
            owner.request_stop()

    def _fail(self, code):
        if self._error_code is None:
            self._error_code = code

    def _status(self):
        status = self._owner.poll_target_status()
        if status.error_code is not None and not (
                self._forced_observed_alive and status.error_code == "target_status_unknown"):
            self._fail("install_target_status_failed")
        receipt = status.exit_receipt
        if receipt is not None:
            self._returncode = receipt.returncode
            if self._returncode != 0 and not self._forced_observed_alive:
                self._fail("install_command_failed")
        return status

    def _collect_streams(self):
        process = getattr(self._owner, "process", None)
        for name in ("stdin", "stdout", "stderr"):
            stream = getattr(self._owner, name, None) if self.platform == "win32" else getattr(process, name, None)
            if stream is not None:
                self._streams[name] = stream
                if name != "stdin" and self.platform != "win32" and self._native_pipe_read:
                    os.set_blocking(stream.fileno(), False)

    def _drain(self):
        for name in ("stdout", "stderr"):
            stream = self._streams.get(name)
            if stream is None or name in self._eof:
                continue
            # Finite work per turn even under a continuously writing process.
            for _ in range(4):
                chunk = self._pipe_read(stream, 65536, self.platform)
                if chunk is None:
                    break
                if type(chunk) is not bytes:
                    raise InstallProcessError("install_pipe_failed")
                if not chunk:
                    self._eof.add(name)
                    break
                self._output_bytes += len(chunk)
                if self._output_bytes > self._limits[2]:
                    self._fail("install_output_limit")
                if name == "stdout":
                    if len(self._stdout) + len(chunk) > self._limits[0]:
                        self._fail("install_stdout_limit")
                    elif self._error_code is None:
                        self._stdout.extend(chunk)
                else:
                    self._stderr.extend(chunk)
                    del self._stderr[:-self._limits[1]]

    def _io_done(self):
        return all(name not in self._streams or name in self._eof for name in ("stdout", "stderr"))

    def _result(self):
        return InstallProcessResult(self._returncode, bytes(self._stdout), bytes(self._stderr),
                                    self._stop.is_set(), self._error_code, self._cleanup_complete)

    def run(self):
        if self._entered:
            raise InstallProcessError("install_process_already_started")
        self._entered = True
        self._worker_id = threading.get_ident()
        deadline = time.monotonic() + self.timeout
        try:
            if self._stop.is_set():
                self._cleanup_complete = True
                return self._result()
            self._owner = self._owner_factory()  # Publish before native start.
            if self._stop.is_set():
                self._owner.request_stop()
            try:
                self._owner.start(self.command, cwd=self.cwd, env=self.env, stderr=subprocess.PIPE)
            finally:
                self._collect_streams()  # Also own partially acquired pipes.
            while True:
                self._drain()
                status = self._status()  # Preserve a failure observed before Cancel.
                if status.exit_receipt is not None or self._error_code or self._stop.is_set():
                    break
                if self.platform.startswith("linux") and self._owner.has_exited():
                    self._fail("install_target_status_failed")
                    break
                if time.monotonic() >= deadline:
                    self._fail("install_process_timeout")
                    break
                self._stop.wait(.01)
        except Exception as error:
            if not (self._stop.is_set() and getattr(error, "code", None) in
                    {"windows_tree_activation_cancelled", "scope_activation_cancelled"}):
                self._fail(getattr(error, "code", None) or "install_process_failed")
        self.finish_cleanup()
        return self._result()

    def finish_cleanup(self):
        """One bounded attempt on the original worker; never adopts another PID."""
        if self._worker_id is not None and self._worker_id != threading.get_ident():
            raise InstallProcessError("install_cleanup_wrong_thread")
        if self._cleanup_complete:
            return True
        self._cleanup_error_code = None
        deadline = time.monotonic() + self.cleanup_seconds
        owner = self._owner
        if owner is not None:
            try:
                before = self._status()
                alive = before.identity is not None and before.exit_receipt is None and before.error_code is None
                if self.platform.startswith("linux"):
                    alive = alive and not owner.has_exited()
                owner.signal_stop()
                self._forced_observed_alive = self._forced_observed_alive or (self._stop.is_set() and alive)
            except Exception:
                # The original owner finish proof may still succeed after an
                # early signal error (e.g. an already removed cgroup).
                pass
            try:
                while not self._io_done() and time.monotonic() < deadline:
                    self._drain()
                    if not self._io_done():
                        time.sleep(.005)
            except Exception:
                self._fail("install_pipe_failed")
                self._cleanup_error_code = "install_pipe_cleanup_incomplete"
                return False
            if not self._io_done():
                self._cleanup_error_code = "install_pipe_cleanup_incomplete"
                return False  # Windows finish must not close an unread pipe.
            remaining = max(.001, deadline-time.monotonic())
            try:
                complete = (owner.finish(timeout=remaining) if self.platform == "win32"
                            else owner.finish(deadline=deadline)) is True
            except Exception:
                complete = False
            if not complete:
                self._cleanup_error_code = "install_tree_cleanup_incomplete"
                return False
            self._status()
        if self.platform.startswith("linux"):
            for name, stream in self._streams.items():
                if name in self._closed:
                    continue
                self._closed.add(name)
                try:
                    stream.close()
                except Exception:
                    self._close_uncertain = True
        if self._close_uncertain:
            self._cleanup_error_code = "install_stdio_close_uncertain"
            return False
        self._cleanup_complete = True
        return True


__all__ = ["InstallProcess", "InstallProcessError", "InstallProcessResult"]
