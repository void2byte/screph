"""Recovery must acquire cleanup-backed authority before touching artifacts."""

from dataclasses import replace
from datetime import datetime, timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from screph_process.linux_process_identity import LinuxProcessBirth, LinuxProcessBirthState
from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetIdentity
from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity, LinuxScopeRecoveryResult
from screph_process.windows_process_tree_contracts import (
    WindowsProcessBirth as NativeWindowsProcessBirth,
    WindowsProcessTreeExitReceipt,
    WindowsProcessTreeIdentity,
)
from project_core import ArtifactStore
from training_experiments.resume_checkpoint import (
    resume_checkpoint_paths,
    write_resume_checkpoint_metadata,
)
from training_experiments.run_control import ProcessIdentity, RunControlStore, RunState, WindowsProcessBirth
from training_experiments.run_control import recovery
from training_experiments.run_control.execution_contracts import (
    ExecutionActivation,
    ExecutionCleanupEvidence,
    ExecutionRecoveryEvidence,
    FinalizationKind,
)
from training_experiments.run_control.store import RunControlConflictError


def _forbidden(*_args, **_kwargs):
    pytest.fail("Recovery used publication or native signalling without authority")


def _run(tmp_path, *, platform="linux", activated=True):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    store = RunControlStore.create(
        work_dir / "control.sqlite3", run_id="run:recovery",
        experiment_id="experiment:recovery", spec_ref="experiments/recovery/spec.json",
        spec_digest="sha256:" + "3" * 64, attempt_id="attempt:recovery",
    )
    if platform == "linux":
        birth = LinuxProcessBirth(4301, 48002, "1" * 32, "2" * 32, 4026531836)
    else:
        birth = WindowsProcessBirth(pid=4301, process_create_time=1000.5)
    identity = ProcessIdentity(birth, "launch:recovery", "attempt:recovery")
    lease = "lease:supervisor"
    if activated:
        store.activate_supervisor(identity, lease_nonce=lease, owner_id="supervisor:recovery")
    else:
        store.record_supervisor_launch(identity)
    spec = SimpleNamespace(
        attempt_id=identity.attempt_id, launch_nonce=identity.launch_nonce,
        lease_nonce=lease, publication=SimpleNamespace(
            run_id=store.run_id, run_token="recovery", task_ref="task:recovery",
            experiment_spec_ref=store.snapshot().spec_ref,
            experiment_spec_digest=store.snapshot().spec_digest,
            artifact_root=str(artifacts), work_dir=str(work_dir), epochs=2,
        ),
    )
    return store, identity, spec


def _expire(store):
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z'")


def _admit_worker(store, identity, spec):
    if identity.platform == "linux":
        containment = LinuxScopeRecoveryIdentity(
            version=1, machine_id=identity.birth.machine_id, boot_id=identity.birth.boot_id,
            unit_name="screph-recovery.scope", invocation_id="5" * 32, launch_nonce="4" * 32,
            root_mount_id_unique=41, control_group="/user.slice/screph-recovery.scope",
            group_inode=55, root_device_major=0, root_device_minor=28,
        )
        native = LinuxScopeTargetIdentity(pid=4400, start_ticks=48004, launch_nonce=containment.launch_nonce)
        birth = replace(identity.birth, pid=native.pid, start_ticks=native.start_ticks)
    else:
        native = WindowsProcessTreeIdentity(
            NativeWindowsProcessBirth(pid=4400, creation_time_ticks=116444756005000000),
            launch_nonce="4" * 32, job_token="5" * 32,
        )
        containment = native
        birth = WindowsProcessBirth(pid=native.birth.pid, process_create_time=2000.5)
    contained = store.record_execution_containment(
        containment, expected_snapshot=store.snapshot(), lease_nonce=spec.lease_nonce,
    )
    worker = ProcessIdentity(birth, identity.launch_nonce, identity.attempt_id)
    store.record_execution_activation(
        ExecutionActivation(contained.execution.containment_digest, native, worker),
        lease_nonce=spec.lease_nonce,
    )
    store.mark_training_started(lease_nonce=spec.lease_nonce)
    return containment, native


def _record_cleanup(
    store, spec, native=None, *, unknown_result=False,
    primary_failure_code=None, target_status_error_code=None, exit_code=0,
):
    execution = store.snapshot().execution
    if native is None or unknown_result:
        receipt = None
    elif type(native) is LinuxScopeTargetIdentity:
        receipt = LinuxScopeTargetExitReceipt(native, exit_code=exit_code)
    else:
        receipt = WindowsProcessTreeExitReceipt(native, exit_code=exit_code)
    evidence = ExecutionCleanupEvidence(
        execution.containment_digest, execution.activation_digest, receipt,
        "target_status_unknown" if unknown_result else target_status_error_code,
        True, True, True, primary_failure_code,
    )
    return store.record_execution_cleanup(evidence, lease_nonce=spec.lease_nonce)


def _absent(monkeypatch, identity):
    if identity.platform == "linux":
        monkeypatch.setattr(
            "screph_process.linux_process_identity.probe_process_birth",
            lambda birth: SimpleNamespace(state=LinuxProcessBirthState.ABSENT),
        )
        monkeypatch.setattr(recovery, "psutil", SimpleNamespace(Process=_forbidden))
    else:
        # This tests the portable consumer; it does not query any native PID.
        monkeypatch.setattr(recovery, "_exact_process", lambda observed: ("absent", None))


def _checkpoint(spec):
    checkpoint, _metadata = resume_checkpoint_paths(spec.publication.work_dir, spec.attempt_id)
    checkpoint.write_bytes(b"owned synthetic recovery checkpoint")
    return write_resume_checkpoint_metadata(
        output_dir=spec.publication.work_dir, task_ref=spec.publication.task_ref,
        run_id=spec.publication.run_id, attempt_id=spec.attempt_id,
        experiment_spec_ref=spec.publication.experiment_spec_ref,
        experiment_spec_digest=spec.publication.experiment_spec_digest,
        completed_epoch=1, total_epochs=2,
    )


@pytest.mark.parametrize("code", ["recovery_removed", "recovery_empty"])
def test_linux_scope_proof_claims_and_reserves_before_checkpoint_io(tmp_path, monkeypatch, code):
    store, identity, spec = _run(tmp_path)
    containment, _native = _admit_worker(store, identity, spec)
    metadata = _checkpoint(spec)
    _expire(store)
    _absent(monkeypatch, identity)
    observed = []

    def probe(original):
        observed.append(original)
        return LinuxScopeRecoveryResult(True, code)

    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", probe)
    original_publish = recovery._publish_local_checkpoint
    publication = []

    def publish(*args):
        authority = store.snapshot()
        publication.append(authority)
        assert authority.lease_nonce != spec.lease_nonce
        assert authority.execution.recovery.scope_result.code == code
        assert authority.execution.reservation.kind is FinalizationKind.INTERRUPTED
        assert authority.execution.reservation.lease_nonce == authority.lease_nonce
        return original_publish(*args)

    monkeypatch.setattr(recovery, "_publish_local_checkpoint", publish)
    result = recovery.reconcile_expired_supervisor(store, spec)

    assert observed == [containment]
    assert len(publication) == 1
    assert result.status == "interrupted"
    assert result.snapshot.lease_nonce is None
    assert result.snapshot.execution.cleanup_proven
    assert result.checkpoint.content_sha256 == metadata.checkpoint_digest
    assert ArtifactStore(spec.publication.artifact_root).current_digest(result.checkpoint.artifact_ref) == metadata.checkpoint_digest
    assert store.events_since()[-1]["event_type"] == "run_interrupted"

    before = store.snapshot()
    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)
    repeated = recovery.reconcile_expired_supervisor(store, spec)
    assert repeated.status == "interrupted"
    assert repeated.checkpoint == result.checkpoint
    assert store.snapshot() == before


@pytest.mark.parametrize("code", [
    "recovery_populated", "recovery_boot_changed", "recovery_host_changed",
    "recovery_mount_changed", "recovery_lookup_failed",
])
def test_unknown_linux_scope_never_claims_or_publishes(tmp_path, monkeypatch, code):
    store, identity, spec = _run(tmp_path)
    containment, _native = _admit_worker(store, identity, spec)
    _expire(store)
    before = store.snapshot()
    _absent(monkeypatch, identity)
    observed = []

    def probe(original):
        observed.append(original)
        return LinuxScopeRecoveryResult(False, code)

    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", probe)
    monkeypatch.setattr(store, "claim_reconciliation", _forbidden)
    monkeypatch.setattr(recovery, "ArtifactStore", _forbidden)
    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert observed == [containment]
    assert result.checkpoint is None
    assert store.snapshot() == before


@pytest.mark.parametrize("probe_failure", ["exception", "inexact_result"])
def test_scope_probe_failure_is_not_cleanup_evidence(tmp_path, monkeypatch, probe_failure):
    store, identity, spec = _run(tmp_path)
    _admit_worker(store, identity, spec)
    _expire(store)
    before = store.snapshot()
    _absent(monkeypatch, identity)

    def probe(_original):
        if probe_failure == "exception":
            raise OSError("unavailable original scope")
        return SimpleNamespace(cleanup_complete=True, code="recovery_removed")

    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", probe)
    monkeypatch.setattr(store, "claim_reconciliation", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)
    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert store.snapshot() == before


@pytest.mark.parametrize("platform", ["linux", "windows"])
@pytest.mark.parametrize("unknown_result", [False, True])
def test_saved_live_cleanup_allows_recovery_without_native_tree_query(
    tmp_path, monkeypatch, platform, unknown_result,
):
    store, identity, spec = _run(tmp_path, platform=platform)
    _containment, native = _admit_worker(store, identity, spec)
    _record_cleanup(store, spec, native, unknown_result=unknown_result)
    _expire(store)
    _absent(monkeypatch, identity)
    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", lambda *_args: None)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "interrupted"
    assert result.snapshot.execution.cleanup is not None
    assert result.snapshot.execution.recovery.scope_result is None
    assert result.snapshot.lease_nonce is None


def test_saved_worker_free_cleanup_is_distinct_from_missing_containment(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path)
    _record_cleanup(store, spec)
    _expire(store)
    _absent(monkeypatch, identity)
    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", lambda *_args: None)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "interrupted"
    assert result.snapshot.execution.containment is None
    assert result.snapshot.execution.cleanup is not None


@pytest.mark.parametrize("cause", ["cleanup", "status", "failed_reservation"])
def test_durable_primary_failure_is_terminal_without_checkpoint_io(tmp_path, monkeypatch, cause):
    store, identity, spec = _run(tmp_path)
    _containment, native = _admit_worker(store, identity, spec)
    failure_code = "target_status_protocol_error" if cause == "status" else "training.worker_failed"
    _record_cleanup(
        store, spec, native,
        primary_failure_code=failure_code if cause == "cleanup" else None,
        target_status_error_code=failure_code if cause == "status" else None,
    )
    old_reservation = None
    if cause == "failed_reservation":
        old_reservation = store.reserve_finalization(
            FinalizationKind.FAILED, expected_snapshot=store.snapshot(),
            lease_nonce=spec.lease_nonce, failure_code=failure_code,
        )
    _expire(store)
    _absent(monkeypatch, identity)
    monkeypatch.setattr(recovery, "ArtifactStore", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)
    monkeypatch.setattr(store, "finish_interruption", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "terminal"
    assert result.snapshot.run_state is RunState.FAILED
    assert result.snapshot.lease_nonce is None
    assert result.checkpoint is None
    assert result.snapshot.execution.primary_failure_code == failure_code
    assert result.snapshot.execution.reservation.kind is FinalizationKind.FAILED
    assert store.events_since()[-1]["payload"]["failure_code"] == failure_code
    if old_reservation is not None:
        assert result.snapshot.execution.reservation != old_reservation
        with pytest.raises(RunControlConflictError):
            store.fail(old_reservation, failure_code=failure_code)


@pytest.mark.parametrize("signal", [None, 9])
def test_target_nonzero_or_forced_stop_alone_is_not_a_durable_primary_failure(tmp_path, monkeypatch, signal):
    store, identity, spec = _run(tmp_path)
    _containment, native = _admit_worker(store, identity, spec)
    execution = store.snapshot().execution
    receipt = LinuxScopeTargetExitReceipt(
        native, exit_code=7 if signal is None else None, termination_signal=signal,
    )
    store.record_execution_cleanup(
        ExecutionCleanupEvidence(
            execution.containment_digest, execution.activation_digest, receipt,
            "target_status_unknown" if signal is not None else None,
            True, True, True, None,
        ),
        lease_nonce=spec.lease_nonce,
    )
    _expire(store)
    _absent(monkeypatch, identity)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", lambda *_args: None)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "interrupted"
    assert result.snapshot.execution.primary_failure_code is None
    assert result.snapshot.execution.reservation.kind is FinalizationKind.INTERRUPTED


def test_windows_missing_root_and_worker_do_not_prove_original_job_cleanup(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path, platform="windows")
    _admit_worker(store, identity, spec)
    _expire(store)
    before = store.snapshot()
    _absent(monkeypatch, identity)
    monkeypatch.setattr(store, "claim_reconciliation", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert result.snapshot == before
    assert store.snapshot() == before


@pytest.mark.parametrize("reserved", [False, True])
def test_old_supervisor_birth_and_ttl_cannot_reclaim_reconciler(tmp_path, monkeypatch, reserved):
    store, identity, spec = _run(tmp_path)
    _record_cleanup(store, spec)
    _expire(store)
    snapshot = store.snapshot()
    claimed = store.claim_reconciliation(
        ExecutionRecoveryEvidence(identity, True, snapshot.execution.containment_digest, None),
        expected_snapshot=snapshot, reconciler_owner_ref="reconciler:previous",
        reconciler_lease_nonce="lease:previous-reconciler",
    )
    if reserved:
        store.reserve_finalization(
            FinalizationKind.INTERRUPTED, expected_snapshot=claimed,
            lease_nonce=claimed.lease_nonce,
        )
    _expire(store)
    before = store.snapshot()
    monkeypatch.setattr(recovery, "_exact_process", _forbidden)
    monkeypatch.setattr(store, "claim_reconciliation", _forbidden)
    monkeypatch.setattr(store, "finish_interruption", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert result.snapshot == before
    assert store.snapshot() == before


def test_claim_cas_conflict_returns_fresh_state_without_artifact_io(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path)
    _admit_worker(store, identity, spec)
    _expire(store)
    before = store.snapshot()
    _absent(monkeypatch, identity)

    def scope_probe(_original):
        store.heartbeat(lease_nonce=spec.lease_nonce)
        return LinuxScopeRecoveryResult(True, "recovery_empty")

    monkeypatch.setattr("screph_process.linux_scope_recovery.probe_recovery_identity", scope_probe)
    monkeypatch.setattr(recovery, "ArtifactStore", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert result.snapshot == store.snapshot()
    assert result.snapshot.lease_revision > before.lease_revision
    assert result.snapshot.execution.recovery is None
    assert result.snapshot.lease_nonce == spec.lease_nonce


def test_reservation_cas_conflict_prevents_checkpoint_publication(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path)
    _record_cleanup(store, spec)
    _expire(store)
    _absent(monkeypatch, identity)
    original_reserve = store.reserve_finalization

    def reserve(kind, *, expected_snapshot, lease_nonce):
        store.heartbeat(lease_nonce=lease_nonce)
        return original_reserve(kind, expected_snapshot=expected_snapshot, lease_nonce=lease_nonce)

    monkeypatch.setattr(store, "reserve_finalization", reserve)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert result.snapshot == store.snapshot()
    assert result.snapshot.execution.recovery is not None
    assert result.snapshot.execution.reservation is None


def test_failed_terminal_cas_does_not_return_or_reuse_old_publication_permit(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path)
    _record_cleanup(store, spec)
    _expire(store)
    _absent(monkeypatch, identity)
    calls = []

    def publish(*_args):
        calls.append("publish")
        return recovery.ResumeCheckpointEvidence("checkpoints/recovery.pt", "sha256:" + "6" * 64, 1, 2)

    def finish(reservation, **_kwargs):
        calls.append(reservation)
        store.heartbeat(lease_nonce=reservation.lease_nonce)
        raise RunControlConflictError("final authority changed")

    monkeypatch.setattr(recovery, "_publish_local_checkpoint", publish)
    monkeypatch.setattr(store, "finish_interruption", finish)
    result = recovery.reconcile_expired_supervisor(store, spec)
    repeated = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == repeated.status == "supervisor_unreachable"
    assert result.checkpoint is repeated.checkpoint is None
    assert result.snapshot == store.snapshot()
    assert len(calls) == 2
    assert result.snapshot.execution.reservation == calls[1]


def test_checkpoint_io_error_finishes_interruption_without_resume_evidence(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path)
    _record_cleanup(store, spec)
    _expire(store)
    _absent(monkeypatch, identity)

    def publish(*_args):
        assert store.snapshot().execution.reservation is not None
        raise OSError("owned checkpoint unavailable")

    monkeypatch.setattr(recovery, "_publish_local_checkpoint", publish)
    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "interrupted"
    assert result.checkpoint is None
    assert result.snapshot.lease_nonce is None
    assert store.events_since()[-1]["payload"].get("last_checkpoint_ref") is None


def test_unactivated_process_that_activates_during_absence_probe_is_not_failed(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path, activated=False)

    def probe(_birth):
        store.activate_supervisor(identity, lease_nonce=spec.lease_nonce, owner_id="supervisor:recovery")
        return SimpleNamespace(state=LinuxProcessBirthState.ABSENT)

    monkeypatch.setattr("screph_process.linux_process_identity.probe_process_birth", probe)
    monkeypatch.setattr(recovery, "ArtifactStore", _forbidden)
    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert result.snapshot == store.snapshot()
    assert result.snapshot.lease_nonce == spec.lease_nonce
    assert result.snapshot.run_state is RunState.QUEUED


def _resumed_unactivated_run(tmp_path, monkeypatch):
    store, identity, spec = _run(tmp_path)
    _record_cleanup(store, spec)
    _checkpoint(spec)
    _expire(store)
    _absent(monkeypatch, identity)
    interrupted = recovery.reconcile_expired_supervisor(store, spec)
    assert interrupted.checkpoint is not None
    resumed = store.prepare_resume_attempt(
        attempt_id="attempt:resume", checkpoint_ref=interrupted.checkpoint.artifact_ref,
        checkpoint_digest=interrupted.checkpoint.content_sha256,
    )
    resume_identity = ProcessIdentity(replace(identity.birth, pid=4500, start_ticks=48006), "launch:resume", resumed.attempt_id)
    store.record_supervisor_launch(resume_identity)
    resume_spec = SimpleNamespace(
        attempt_id=resume_identity.attempt_id, launch_nonce=resume_identity.launch_nonce,
        lease_nonce="lease:resume", publication=spec.publication,
    )
    return store, resume_spec, interrupted.checkpoint


def test_absent_unactivated_resume_keeps_previous_interruption_checkpoint(tmp_path, monkeypatch):
    store, spec, checkpoint = _resumed_unactivated_run(tmp_path, monkeypatch)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "interrupted"
    assert result.snapshot.attempt_id == spec.attempt_id
    assert result.snapshot.lease_nonce is None
    assert result.checkpoint == checkpoint


def test_stale_unactivated_resume_cannot_abort_replacement_attempt(tmp_path, monkeypatch):
    store, spec, checkpoint = _resumed_unactivated_run(tmp_path, monkeypatch)
    observed = store.snapshot()

    def probe(_birth):
        store.abort_resume_before_activation(
            expected_snapshot=observed, reconciler_lease_nonce="lease:other-abort",
            owner_id="reconciler:other",
        )
        store.prepare_resume_attempt(
            attempt_id="attempt:replacement", checkpoint_ref=checkpoint.artifact_ref,
            checkpoint_digest=checkpoint.content_sha256,
        )
        return SimpleNamespace(state=LinuxProcessBirthState.ABSENT)

    monkeypatch.setattr("screph_process.linux_process_identity.probe_process_birth", probe)
    monkeypatch.setattr(recovery, "interrupted_checkpoint_evidence", _forbidden)
    monkeypatch.setattr(recovery, "_publish_local_checkpoint", _forbidden)

    result = recovery.reconcile_expired_supervisor(store, spec)

    assert result.status == "supervisor_unreachable"
    assert result.snapshot == store.snapshot()
    assert result.snapshot.attempt_id == "attempt:replacement"
    assert result.snapshot.run_state is RunState.QUEUED
    assert result.checkpoint is None


def test_unactivated_windows_original_remains_unreachable_after_grace_without_signal(tmp_path, monkeypatch):
    store, _identity, spec = _run(tmp_path, platform="windows", activated=False)
    before = store.snapshot()
    process = SimpleNamespace(create_time=lambda: 1000.5, terminate=_forbidden, kill=_forbidden, wait=_forbidden)
    monkeypatch.setattr(recovery, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(recovery, "psutil", SimpleNamespace(Process=lambda _pid: process))
    created = datetime.fromisoformat(before.attempt_created_at.replace("Z", "+00:00"))

    result = recovery.reconcile_expired_supervisor(
        store, spec, now=created + timedelta(seconds=recovery.ACTIVATION_TIMEOUT_SECONDS + 1),
    )

    assert result.status == "supervisor_unreachable"
    assert store.snapshot() == before


def test_wrong_supervisor_lease_is_still_rejected_before_any_recovery_claim(tmp_path, monkeypatch):
    store, _identity, spec = _run(tmp_path)
    spec.lease_nonce = "lease:foreign"
    monkeypatch.setattr(recovery, "_exact_process", _forbidden)

    with pytest.raises(RuntimeError, match="identity does not match"):
        recovery.reconcile_expired_supervisor(store, spec)
