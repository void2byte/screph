"""Windows Job and anonymous-pipe primitives for contained byte transport."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
import threading
import time

_WAIT_FAILED = 0xFFFFFFFF
_KERNEL = None


def _kernel():
    global _KERNEL
    if _KERNEL is None:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        for name, arguments, result in (
            ("CreateEventW", (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR), wintypes.HANDLE),
            ("SetEvent", (wintypes.HANDLE,), wintypes.BOOL),
            ("WaitForSingleObject", (wintypes.HANDLE, wintypes.DWORD), wintypes.DWORD),
            ("CloseHandle", (wintypes.HANDLE,), wintypes.BOOL),
            ("CancelIoEx", (wintypes.HANDLE, ctypes.c_void_p), wintypes.BOOL),
            ("ReadFile", (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p), wintypes.BOOL),
            ("PeekNamedPipe", (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p), wintypes.BOOL),
        ):
            operation = getattr(kernel, name)
            operation.argtypes, operation.restype = arguments, result
        _KERNEL = kernel
    return _KERNEL


def _os_handle(stream):
    import msvcrt
    return wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))


def read_available_pipe(stream, budget):
    """Read only bytes already buffered in an anonymous pipe; never blocks."""
    available = wintypes.DWORD()
    if not _kernel().PeekNamedPipe(_os_handle(stream), None, 0,
                                   None, ctypes.byref(available), None):
        return b""
    if not available.value:
        return b""
    return os.read(stream.fileno(), min(available.value, budget))


class WindowsPipeReadiness:
    """Wake the single I/O owner on a queued command, a stop or readable stdout.

    ``Event.wait(.002)`` is rounded up to the system timer tick (about 15.6 ms),
    which every request paid two or three times. A watcher thread instead blocks
    in a zero-byte ``ReadFile`` on the child's stdout and sets one native event.
    A synchronous pipe serialises its requests: ``PeekNamedPipe`` would block
    behind that pending read. The I/O owner therefore touches stdout only while
    ``readable`` is set and the watcher is parked, and re-arms it after an empty
    read. A failed or cancelled wait ends the watcher; reading then falls back
    to the previous timer polling.
    """

    def __init__(self, stream):
        self._kernel = _kernel()
        self._stream = stream
        self._handle = _os_handle(stream)
        self._event = self._kernel.CreateEventW(None, False, False, None)
        if not self._event:
            raise OSError(ctypes.get_last_error(), "Process pipe wake event is unavailable")
        self._rearm = threading.Event()
        self._rearm.set()
        self._readable = False
        self._watching = True
        self._closed = False
        self._thread = threading.Thread(target=self._watch, name="process-pipe-readiness", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            self._watching = False
            self._kernel.CloseHandle(self._event)
            self._event = None
            raise

    def _watch(self):
        unused, count = ctypes.c_char(), wintypes.DWORD()
        try:
            while True:
                self._rearm.wait()
                self._rearm.clear()
                if self._closed:
                    return
                readable = self._kernel.ReadFile(self._handle, ctypes.byref(unused), 0,
                                                 ctypes.byref(count), None)
                if not readable:
                    return  # Broken pipe or cancellation: the owner polls from here on.
                self._readable = True
                self.wake()
        finally:
            self._watching = False
            self.wake()

    def watches(self, stream):
        return stream is self._stream

    @property
    def may_read(self):
        return self._readable or not self._watching

    def drained(self):
        if self._readable:
            self._readable = False
            self._rearm.set()

    def wake(self):
        event = self._event
        if event:
            self._kernel.SetEvent(event)

    def wait(self, stop_event, timeout):
        if stop_event.is_set() or self._readable:
            return
        event = self._event
        if not event or self._kernel.WaitForSingleObject(
                event, max(1, int(timeout * 1000))) == _WAIT_FAILED:
            stop_event.wait(timeout)

    def close(self, timeout=1.0):
        """Unblock and join the watcher before its pipe handle may be closed."""
        self._closed = True
        self._rearm.set()
        deadline = time.monotonic() + timeout
        while self._thread.is_alive():
            # The read may start between two cancellations; repeat until joined.
            self._kernel.CancelIoEx(self._handle, None)
            self._thread.join(.01)
            if time.monotonic() >= deadline:
                return False
        event, self._event = self._event, None
        if event:
            self._kernel.CloseHandle(event)
        return True


def start_pipe_readiness(stream):
    """Timer polling remains the behaviour when the watcher cannot be created."""
    try:
        return WindowsPipeReadiness(stream) if stream is not None else None
    except Exception:
        return None


def read_gated_pipe(readiness, stream, budget):
    if readiness is None or not readiness.watches(stream):
        return read_available_pipe(stream, budget)
    if not readiness.may_read:
        return b""
    data = read_available_pipe(stream, budget)
    if not data:
        readiness.drained()
    return data


def wait_pipe_io(readiness, stop_event, timeout):
    if readiness is None:
        stop_event.wait(timeout)
    else:
        readiness.wait(stop_event, timeout)


def close_pipe_readiness(readiness):
    return readiness is None or readiness.close()


class WindowsPipeProcessOwner:
    kind = "windows_job"

    def __init__(self, cleanup_error, *, process_tree=False):
        self._cleanup_error = cleanup_error
        self.process = self.job = None
        self.contained = False
        self._termination_attempted = self._terminated = False
        self._root_kill_attempted = False
        self._closed = False
        self.target_exit_code = None
        self._process_tree = process_tree
        self._root_reaped = False
        self._job_empty = False
        self._pending_stop_witness = None
        self._windows_forced_stop_confirmed = False
        self._launch_stage = "not_started"
        self._readiness = None

    def start(self, command, cwd, *, env=None):
        from .windows_job import WINDOWS_CREATE_SUSPENDED, WindowsJob
        self._launch_stage = "job_creation"
        self.job = WindowsJob()
        self._launch_stage = "process_creation"
        self.process = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, shell=False, env=env,
            creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                           | WINDOWS_CREATE_SUSPENDED),
        )
        # A failed assignment/resume never becomes an uncontained fallback.
        self._launch_stage = "process_activation"
        self.job.assign_and_resume(int(self.process._handle), self.process.pid)
        self.contained = True
        self._launch_stage = "started"
        self._readiness = start_pipe_readiness(self.process.stdout)

    @property
    def launch_diagnostic(self):
        """Bounded stages only; command arguments and system thread identities stay private."""
        job = self.job
        started = getattr(job, "activation_started_at", None)
        return {
            "stage": self._launch_stage,
            "activation_stage": getattr(job, "activation_stage", "not_started"),
            "activation_elapsed_s": round(time.monotonic() - started, 3) if started else None,
            "threads_examined": getattr(job, "activation_threads_examined", 0),
        }

    def has_exited(self):
        self.target_exit_code = self.process.poll()
        return self.target_exit_code is not None

    def read_available(self, stream, budget):
        return read_gated_pipe(self._readiness, stream, budget)

    def write_available(self, data):
        # This stays on the I/O owner; GUI Job termination revokes a native stall.
        return self.process.stdin.write(data)

    def wait_for_io(self, _pending, stop_event, timeout):
        wait_pipe_io(self._readiness, stop_event, timeout)

    def wake(self):
        readiness = self._readiness
        if readiness is not None:
            readiness.wake()

    def interrupt(self):
        if self._process_tree:
            self.prepare_stop(True)
        self.signal_stop()

    def prepare_stop(self, force_requested):
        if not self._process_tree or self._terminated:
            return
        self._pending_stop_witness = None
        if (force_requested is not True or not self.contained
                or self.process is None or self.job is None or self._termination_attempted):
            return
        try:
            # Original Popen handle observation immediately precedes Job
            # termination. Exit code 1 alone cannot establish our own stop.
            self.target_exit_code = self.process.poll()
            if self.target_exit_code is None:
                self._pending_stop_witness = (self.process, self.job)
        except BaseException as exc:
            self._cleanup_error("target_observe", exc)

    def signal_stop(self):
        if self.job is not None and not self._termination_attempted:
            self._termination_attempted = True
            try:
                witness = self._pending_stop_witness
                self.job.terminate(1)
                self._terminated = True
                if (witness is not None and witness[0] is self.process and witness[1] is self.job):
                    self._windows_forced_stop_confirmed = True
            except BaseException as exc:
                self._cleanup_error("job_terminate", exc)
            finally:
                self._pending_stop_witness = None
        if (self.process is not None and not self._root_kill_attempted
                and (not self.contained or not self._terminated)):
            # Includes the owned suspended root before failed assignment.
            self._root_kill_attempted = True
            try:
                self.process.kill()
            except BaseException as exc:
                self._cleanup_error("root_kill", exc)

    def finish_process(self, *, timeout):
        deadline = time.monotonic() + timeout
        if not close_pipe_readiness(self._readiness):
            self._cleanup_error("pipe_readiness", TimeoutError("Pipe watcher did not stop"))
        try:
            if self.process is None:
                self._root_reaped = True
            elif not self._root_reaped:
                self.target_exit_code = self.process.wait(timeout=timeout)
                self._root_reaped = True
        except BaseException as exc:
            self._cleanup_error("root_reap", exc)
            return False, None
        if self._process_tree and self.job is not None:
            try:
                while not self.job.is_empty():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Owned Windows Job still contains processes")
                    time.sleep(min(.005, remaining))
                self._job_empty = True
            except BaseException as exc:
                self._cleanup_error("job_empty", exc)
        return True, self.target_exit_code if self.process is not None else -1

    def prepare_retry(self):
        if self._process_tree and not self._terminated and self.job is not None:
            self._termination_attempted = False
        if self._process_tree and not self._root_reaped and self.process is not None:
            self._root_kill_attempted = False

    def close_containment(self):
        if self.job is None:
            self._closed = True
            return
        if self._process_tree and (not self._root_reaped or not self._job_empty):
            return  # Retain the original Job handle until zero ActiveProcesses.
        try:
            # Independently attempt KILL_ON_JOB_CLOSE after other failures.
            self.job.close()
            self._closed = True
            self.job = None
        except BaseException as exc:
            self._cleanup_error("job_close", exc)

    @property
    def released(self):
        return self._closed

    @property
    def windows_forced_stop_confirmed(self):
        return self._windows_forced_stop_confirmed

    @property
    def cleanup_status(self):
        if self.process is None and self._closed:
            return "not_started"
        if not self._terminated:
            return "job_terminate_failed"
        if self._process_tree and not self._job_empty:
            return "job_not_empty"
        return "job_terminated_and_closed" if self._closed else "job_close_failed"
