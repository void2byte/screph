"""Worker-only observation of the attached supervisor's separate inner tree.

The outer GUI scope does not contain a relocated Linux worker scope. Only live
durable cleanup evidence, or a read-only observation after original supervisor
exit, closes this barrier. This observer never claims a lease or finalizes state.
"""
from __future__ import annotations

from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity, probe_recovery_identity
from screph_process.linux_scope_contracts import LinuxScopeTargetIdentity
from screph_process.linux_process_identity import (
    LinuxProcessBirth, LinuxProcessBirthState, LinuxProcessBirthResult, probe_process_birth,
)
from training_experiments.run_control import RunControlConflictError, RunState


class AttachedSupervisorGuard:
    def __init__(self, store, spec, *, recovery_probe=probe_recovery_identity,
                 birth_probe=probe_process_birth):
        self.store, self.spec = store, spec
        self.recovery_probe = recovery_probe
        self.birth_probe = birth_probe
        self._last_probe = None
        self._last_identity = None
        self._birth_result = None

    def _snapshot(self):
        snapshot = self.store.snapshot()
        if (snapshot.run_id != self.spec.publication.run_id
                or snapshot.attempt_id != self.spec.attempt_id
                or snapshot.execution.attempt_id != self.spec.attempt_id):
            raise RuntimeError("Attached supervisor attempt changed")
        return snapshot

    def cancel(self):
        snapshot = self._snapshot()
        if snapshot.is_terminal or snapshot.execution.cleanup_proven is True:
            return True
        if snapshot.run_state is not RunState.RUNNING:
            return False  # PREPARING must first acquire its exact durable lease.
        try:
            self.store.request_cancel()
        except RunControlConflictError:
            current = self._snapshot()
            if current.is_terminal or current.execution.cleanup_proven is True:
                return True
            raise
        return True

    def reset_probe(self):
        self._last_probe = self._last_identity = None
        self._birth_result = None

    def __call__(self, *, supervisor_exited, guardian_exited=False, target_identity=None):
        snapshot = self._snapshot()
        if snapshot.execution.cleanup_proven is True:
            return True
        if supervisor_exited is not True:
            if guardian_exited is not True:
                return False
            original = snapshot.process_identity
            if (original is None or type(original.birth) is not LinuxProcessBirth
                    or original.attempt_id != self.spec.attempt_id
                    or original.launch_nonce != self.spec.launch_nonce
                    or type(target_identity) is not LinuxScopeTargetIdentity
                    or (original.birth.pid, original.birth.start_ticks)
                    != (target_identity.pid, target_identity.start_ticks)):
                return False
            if self._birth_result is None:
                self._birth_result = self.birth_probe(original.birth, timeout=2.0)
            if (type(self._birth_result) is not LinuxProcessBirthResult
                    or self._birth_result.state is not LinuxProcessBirthState.ABSENT):
                return False
        identity = snapshot.execution.containment
        if type(identity) is not LinuxScopeRecoveryIdentity:
            # Includes admitted PREPARING with no persisted original inner
            # identity, and Windows after losing its original live Job owner.
            return False
        if self._last_probe is None or self._last_identity != identity:
            self._last_identity = identity
            self._last_probe = self.recovery_probe(identity, timeout=2.0)
        return self._last_probe.cleanup_complete is True


__all__ = ["AttachedSupervisorGuard"]
