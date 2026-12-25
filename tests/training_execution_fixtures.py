"""Synthetic ownership evidence for tests; no process or native I/O."""
from __future__ import annotations

import hashlib
import sqlite3

from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetIdentity
from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity
from screph_process.windows_process_tree_contracts import (
    WindowsProcessBirth as NativeWindowsProcessBirth,
    WindowsProcessTreeExitReceipt,
    WindowsProcessTreeIdentity,
)
from training_experiments.run_control import (
    ExecutionActivation, ExecutionCleanupEvidence, ExecutionRecoveryEvidence, FinalizationKind,
    LinuxProcessBirth, ProcessIdentity, WindowsProcessBirth,
)


def activation_for_worker(store, worker):
    snapshot = store.snapshot()
    containment = snapshot.execution.containment
    nonce = containment.launch_nonce
    if worker.platform == "linux":
        native = LinuxScopeTargetIdentity(worker.pid, worker.birth.start_ticks, nonce)
    else:
        token = getattr(containment, "job_token", "7" * 32)
        native = WindowsProcessTreeIdentity(NativeWindowsProcessBirth(worker.pid, 133400736001250001), nonce, token)
    return ExecutionActivation(snapshot.execution.containment_digest, native, worker)


def admit_execution(store, lease_nonce, *, worker=None):
    snapshot = store.snapshot()
    supervisor = snapshot.process_identity
    if worker is None:
        birth = supervisor.birth
        if supervisor.platform == "linux":
            child_birth = LinuxProcessBirth(birth.pid + 1, birth.start_ticks + 1, birth.machine_id, birth.boot_id, birth.pid_namespace_inode)
        else:
            child_birth = WindowsProcessBirth(birth.pid + 1, birth.process_create_time + 1)
        worker = ProcessIdentity(child_birth, supervisor.launch_nonce, supervisor.attempt_id)
    nonce = hashlib.sha256((snapshot.attempt_id + ":owner").encode()).hexdigest()[:32]
    if supervisor.platform == "linux":
        unit = f"screph-{nonce}.scope"
        containment = LinuxScopeRecoveryIdentity(1, supervisor.birth.machine_id, supervisor.birth.boot_id,
            unit, "6" * 32, nonce, 901, f"/app.slice/{unit}", 555, 0, 42)
    else:
        token = hashlib.sha256((snapshot.attempt_id + ":job").encode()).hexdigest()[:32]
        containment = WindowsProcessTreeIdentity(NativeWindowsProcessBirth(worker.pid, 133400736001250001), nonce, token)
    store.record_execution_containment(containment, expected_snapshot=snapshot, lease_nonce=lease_nonce)
    activation = activation_for_worker(store, worker)
    store.record_execution_activation(activation, lease_nonce=lease_nonce)
    return activation


def record_cleanup(store, lease_nonce, *, exit_code=0, signal=None, status_error=None, primary_failure=None, receipt=True):
    execution = store.snapshot().execution
    activation = execution.activation
    target_exit = None
    if activation is not None and receipt:
        native = activation.native_identity
        if type(native) is LinuxScopeTargetIdentity:
            target_exit = LinuxScopeTargetExitReceipt(native, None if signal is not None else exit_code, signal, False)
        else:
            target_exit = WindowsProcessTreeExitReceipt(native, exit_code)
    if activation is not None and target_exit is None and status_error is None:
        status_error = "target_status_unknown"
    evidence = ExecutionCleanupEvidence(execution.containment_digest, execution.activation_digest, target_exit,
        status_error, True, True, True, primary_failure)
    store.record_execution_cleanup(evidence, lease_nonce=lease_nonce)
    return evidence


def completion_permit(store, lease_nonce):
    record_cleanup(store, lease_nonce)
    return store.reserve_finalization(FinalizationKind.COMPLETED, expected_snapshot=store.snapshot(), lease_nonce=lease_nonce)


def interrupt_after_cleanup(store, lease_nonce, *, reconciler_nonce="lease:reconciler", checkpoint_ref=None, checkpoint_digest=None, epoch=None):
    if store.snapshot().execution.cleanup is None:
        record_cleanup(store, lease_nonce)
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z', revision = revision + 1 WHERE nonce = ?", (lease_nonce,))
    snapshot = store.snapshot()
    evidence = ExecutionRecoveryEvidence(snapshot.process_identity, True, snapshot.execution.containment_digest, None)
    claimed = store.claim_reconciliation(evidence, expected_snapshot=snapshot,
        reconciler_owner_ref="reconciler:test", reconciler_lease_nonce=reconciler_nonce)
    permit = store.reserve_finalization(FinalizationKind.INTERRUPTED, expected_snapshot=claimed, lease_nonce=reconciler_nonce)
    return store.finish_interruption(permit, reason="process_missing", last_checkpoint_ref=checkpoint_ref,
        last_checkpoint_digest=checkpoint_digest, checkpoint_epoch=epoch)
