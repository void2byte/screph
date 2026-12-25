"""Nonblocking Linux pipes and unreaped-session lifetime for private workers."""
from __future__ import annotations

import os
import selectors
import signal
import subprocess
import time

from .linux_session import LinuxOwnedSession, require_linux_session_support


class LinuxPipeIO:
    """Shared nonblocking descriptors, independent of containment authority."""

    def __init__(self, cleanup_error):
        self._cleanup_error = cleanup_error
        self.process = None
        self._selector = None
        self._stdin_registered = False
        self._eof = set()
        self._selector_closed = False

    def _setup_pipes(self):
        self._selector = selectors.DefaultSelector()
        for name in ("stdin", "stdout", "stderr"):
            stream = getattr(self.process, name)
            os.set_blocking(stream.fileno(), False)
            if name != "stdin":
                self._selector.register(stream, selectors.EVENT_READ)

    def read_available(self, stream, budget):
        descriptor = stream.fileno()
        if descriptor in self._eof:
            return b""
        try:
            data = os.read(descriptor, budget)
        except BlockingIOError:
            return b""
        if not data:
            self._eof.add(descriptor)
            self._selector.unregister(stream)
        return data

    def write_available(self, data):
        try:
            return os.write(self.process.stdin.fileno(), data)
        except BlockingIOError:
            return 0

    def wait_for_io(self, pending, stop_event, timeout):
        if stop_event.is_set():
            return
        if pending != self._stdin_registered:
            if pending:
                self._selector.register(self.process.stdin, selectors.EVENT_WRITE)
            else:
                self._selector.unregister(self.process.stdin)
            self._stdin_registered = pending
        self._selector.select(timeout)

    def interrupt(self):
        # All pipes are nonblocking. GUI kill only sets the shared event;
        # the I/O owner reaches signal_stop without any native write stall.
        pass

    def _close_selector(self):
        self._selector_closed = self._selector is None
        if self._selector is not None:
            try:
                self._selector.close()
                self._selector_closed = True
                self._selector = None
            except BaseException as exc:
                self._cleanup_error("selector_close", exc)


class LinuxPipeProcessOwner(LinuxPipeIO):
    kind = "linux_owned_session"

    def __init__(self, cleanup_error):
        super().__init__(cleanup_error)
        self.session = None
        self.contained = False
        self._stop_attempted = False
        self._root_reaped = False
        self._session_status = "not_started"
        self._session_closed = False
        self.target_exit_code = None

    def start(self, command, cwd, *, env=None):
        require_linux_session_support()
        self.process = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, shell=False, start_new_session=True, env=env,
        )
        self._session_status = "session_unconfirmed"
        # No command reaches this trusted worker before SID/pidfd capture.
        self.session = LinuxOwnedSession(self.process.pid)
        self._setup_pipes()
        self.contained = True

    def has_exited(self):
        # Popen.poll()/wait() would release the PID which reserves this SID.
        return self.session.has_exited()

    def signal_stop(self):
        if self.process is None or self._stop_attempted:
            return
        self._stop_attempted = True
        try:
            if self.session is not None:
                self.session.signal_leader(signal.SIGKILL)
            # Failed ownership capture supplies no signal authority over a
            # numeric PID/PGID. Closing our stdin below delivers EOF to the
            # trusted worker which has not received its first command.
        except BaseException as exc:
            self._cleanup_error("session_signal", exc)

    def finish_process(self, *, timeout):
        if self.process is None:
            self._session_status = "not_started"
            return True, -1
        if self.session is None:
            # A failed ownership capture cannot prove the SID is empty. Keep
            # the leader unreaped and all references for a blocked owner.
            self._cleanup_error("session_cleanup", RuntimeError("Linux session ownership was not captured"))
            return False, None
        deadline = time.monotonic() + timeout
        try:
            while not self.session.has_exited():
                if time.monotonic() >= deadline:
                    raise TimeoutError("Owned process leader exit was not confirmed")
                time.sleep(.005)
            self._session_status, error = self.session.cleanup(timeout=max(0, deadline - time.monotonic()))
            if self._session_status != "session_empty" or error:
                self._cleanup_error("session_cleanup", RuntimeError("Owned process session cleanup failed"))
                return False, None
            exit_code = self.process.wait(timeout=max(.001, deadline - time.monotonic()))
            self.target_exit_code = exit_code
            self._root_reaped = True
            return True, exit_code
        except BaseException as exc:
            self._cleanup_error("root_reap", exc)
            return False, None

    def close_containment(self):
        # Selector release is independent; an unconfirmed SID keeps its pidfd.
        self._close_selector()
        self._session_closed = self.process is None
        if self.session is not None and self._root_reaped and self._session_status == "session_empty":
            try:
                self.session.close()
                self._session_closed = True
                self.session = None
            except BaseException as exc:
                self._cleanup_error("session_close", exc)

    @property
    def released(self):
        return self._session_closed and self._selector_closed

    @property
    def cleanup_status(self):
        return self._session_status
