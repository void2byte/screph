"""Byte transport adapter for the existing atomic Windows process-tree owner."""
from __future__ import annotations

from types import SimpleNamespace
import math
import time

from .windows_process_tree import (
    MAX_WINDOWS_TREE_TIMEOUT, WindowsProcessTreeError, WindowsProcessTreeOwner,
)
from .pipe_transport_windows import (
    close_pipe_readiness, read_gated_pipe, start_pipe_readiness, wait_pipe_io,
)


class WindowsAtomicPipeProcessOwner:
    kind = "windows_job"

    def __init__(self, cleanup_error, *, start_deadline=None):
        if start_deadline is not None and (type(start_deadline) not in (int, float)
                                           or not math.isfinite(start_deadline)):
            raise ValueError("Finite process start deadline required")
        self._cleanup_error = cleanup_error
        self._start_deadline = start_deadline
        self._start_timeout = None
        self._tree = WindowsProcessTreeOwner()
        self.process = None
        self.contained = False
        self.target_exit_code = None
        self._readiness = None

    def start(self, command, cwd, *, env=None):
        try:
            options = {}
            if self._start_deadline is not None:
                remaining = self._start_deadline - time.monotonic()
                if remaining <= 0:
                    raise WindowsProcessTreeError("windows_tree_timeout")
                self._start_timeout = min(MAX_WINDOWS_TREE_TIMEOUT, remaining)
                options["timeout"] = self._start_timeout
            self._tree.start(command, cwd=cwd, env=env, **options)
            self.contained = True
            self._readiness = start_pipe_readiness(self._tree.stdout)
        finally:
            status = self._tree.target_status
            streams = {name: getattr(self._tree, name) for name in ("stdin", "stdout", "stderr")}
            if status.identity is not None or any(streams.values()):
                self.process = SimpleNamespace(
                    pid=status.identity.birth.pid if status.identity is not None else 0, **streams,
                )

    def request_stop(self):
        # This intent also reaches a suspended child while start holds its lock.
        self._tree.request_stop()

    def interrupt(self):
        self.request_stop()
        # A pipe write can be blocked outside the transport's owner guard.
        # Revoke the exact retained Job now so the writer can reach its drain.
        # signal_stop never waits for an in-progress start/tree lock.
        self._tree.signal_stop()

    def has_exited(self):
        status = self._tree.poll_target_status()
        if status.error_code is not None:
            raise RuntimeError(status.error_code)
        self.target_exit_code = status.exit_receipt.exit_code if status.exit_receipt else None
        return status.exit_receipt is not None

    def read_available(self, stream, budget):
        return read_gated_pipe(self._readiness, stream, budget)

    def write_available(self, data):
        return self.process.stdin.write(data)

    def wait_for_io(self, _pending, stop_event, timeout):
        wait_pipe_io(self._readiness, stop_event, timeout)

    def wake(self):
        readiness = self._readiness
        if readiness is not None:
            readiness.wake()

    def signal_stop(self):
        self._tree.signal_stop()

    def finish_process(self, *, timeout):
        # The tree closes its streams: the stdout watcher must leave its read first.
        if not close_pipe_readiness(self._readiness):
            self._cleanup_error("pipe_readiness", TimeoutError("Pipe watcher did not stop"))
        complete = self._tree.finish(timeout=timeout)
        receipt = self._tree.target_status.exit_receipt
        self.target_exit_code = receipt.exit_code if receipt is not None else None
        if not complete:
            self._cleanup_error("windows_tree_cleanup", RuntimeError(self._tree.cleanup_error_code))
        return complete, (self.target_exit_code if self.target_exit_code is not None else -1) if complete else None

    def close_containment(self):
        # finish() releases streams, original handles and the empty Job together.
        pass

    @property
    def released(self):
        return self._tree.released

    @property
    def cleanup_status(self):
        if self.released:
            return "job_terminated_and_closed" if self.process is not None else "not_started"
        return "job_not_released"

    @property
    def launch_diagnostic(self):
        return {"stage": "atomic_windows_tree", "activation_stage": "started" if self.contained else "starting",
                "start_deadline": self._start_deadline, "start_timeout_s": self._start_timeout,
                "tree": self._tree.launch_diagnostic}
