"""Cgroup process-tree admission for the shared nonblocking byte transport."""
from __future__ import annotations

import os
import subprocess
import time

from .linux_scope import LinuxScopeError, LinuxScopeProcessOwner

from .pipe_transport_linux import LinuxPipeIO


class LinuxScopePipeProcessOwner(LinuxPipeIO):
    """The scope is the sole process authority; Popen represents its guardian."""

    kind = "linux_scope"

    def __init__(self, cleanup_error):
        super().__init__(cleanup_error)
        self.scope = LinuxScopeProcessOwner()
        self.contained = False
        self._target_status = self.scope.target_status
        self._stop_witness = None

    def start(self, command, cwd, *, env=None):
        try:
            self.scope.start(list(command), cwd=cwd, env=dict(os.environ) if env is None else env,
                             stderr=subprocess.PIPE)
        finally:
            # Preserve the exact guardian after a partial launch failure.
            self.process = self.scope.process
            self._target_status = self.scope.target_status
        self._setup_pipes()
        self.contained = True

    def has_exited(self):
        self._target_status = self.scope.poll_target_status()
        if self._target_status.error_code is not None:
            raise LinuxScopeError(self._target_status.error_code)
        if self._target_status.exit_receipt is not None:
            return True
        # A dead guardian is a reason to finish/drain, never target exit proof.
        return self.scope.has_exited()

    def signal_stop(self):
        # finish() already requests stop and may recover a benign write failure
        # against a pruned original group through its independent emptiness
        # proof. An early duplicate signal must not create a sticky I/O error.
        pass

    def prepare_stop(self, force_requested):
        # The observation must precede our original-scope stop. Unknown status
        # already present here never becomes an expected cancellation outcome.
        self._target_status = self.scope.poll_target_status()
        if (force_requested is True and self._stop_witness is None
                and self._target_status.error_code is None
                and self._target_status.identity is not None
                and self._target_status.exit_receipt is None
                and self.scope.has_exited() is False):
            self._stop_witness = self._target_status.identity

    def finish_process(self, *, timeout):
        finished = self.scope.finish(deadline=time.monotonic() + timeout)
        self._target_status = self.scope.target_status
        if finished is not True:
            self._cleanup_error("scope_cleanup", LinuxScopeError("scope_cleanup_unconfirmed"))
        return self.process is None or self.scope.leader_reaped, self.guardian_exit_code

    def close_containment(self):
        self._close_selector()

    @property
    def target_status(self):
        return self._target_status

    @property
    def target_exit_code(self):
        status = self._target_status
        receipt = status.exit_receipt
        if status.error_code is None and receipt is not None and receipt.identity == status.identity:
            return receipt.returncode
        return None

    @property
    def guardian_exit_code(self):
        return self.process.returncode if self.scope.leader_reaped and self.process is not None else None

    @property
    def target_observed_alive_before_stop(self):
        return self._stop_witness is not None and self._target_status.identity == self._stop_witness

    @property
    def target_status_unobservable_after_stop(self):
        status = self._target_status
        return (self._stop_witness is not None and status.identity == self._stop_witness
                and status.exit_receipt is None and status.error_code == "target_status_unknown")

    @property
    def released(self):
        return self.scope.released is True and self._selector_closed

    @property
    def cleanup_status(self):
        return self.scope.cleanup_status
