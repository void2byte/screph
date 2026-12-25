"""Store authority tests using synthetic portable receipts, never native I/O."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import threading

import pytest

from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity, LinuxScopeRecoveryResult
from screph_process.windows_process_tree_contracts import WindowsProcessTreeExitReceipt
from project_core import canonical_json_bytes, sha256_bytes
from training_experiments.run_control import (
    AttemptState, ExecutionCleanupEvidence, ExecutionRecoveryEvidence, FinalizationKind,
    LinuxProcessBirth, ProcessIdentity, RunControlCancelPendingError, RunControlConflictError,
    RunControlPrimaryFailureError, RunControlStore, RunControlStoreError, RunState, WindowsProcessBirth,
    export_training_run_snapshot,
)
from training_execution_fixtures import admit_execution, completion_permit, record_cleanup

_DIGEST = "sha256:" + "1" * 64
_LEASE = "lease:owner"


def _store(tmp_path, platform="linux", *, admit=True, running=True):
    store = RunControlStore.create(tmp_path / "control.sqlite3", run_id="run:owner",
        experiment_id="experiment:owner", spec_ref="experiments/spec.json", spec_digest=_DIGEST,
        attempt_id="attempt:owner")
    birth = (LinuxProcessBirth(4321, 10000, "1" * 32, "2" * 32, 789)
             if platform == "linux" else WindowsProcessBirth(4321, 1787479200.125))
    store.activate_supervisor(ProcessIdentity(birth, "launch:owner", "attempt:owner"),
        lease_nonce=_LEASE, owner_id="supervisor:owner")
    if admit:
        admit_execution(store, _LEASE)
    if running:
        store.mark_training_started(lease_nonce=_LEASE)
    return store


def _reserve(store, kind, *, failure_code=None):
    return store.reserve_finalization(kind, expected_snapshot=store.snapshot(), lease_nonce=_LEASE,
        failure_code=failure_code)


def _complete(store, permit):
    return store.complete(permit, output_manifest_ref="experiments/output.json", output_manifest_digest=_DIGEST)


def _expire(store, lease=_LEASE):
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z', revision = revision + 1 WHERE nonce = ?",
            (lease,))


def _recovery(snapshot, *, scope=False):
    result = LinuxScopeRecoveryResult(True, "recovery_empty") if scope else None
    return ExecutionRecoveryEvidence(snapshot.process_identity, True, snapshot.execution.containment_digest, result)


def _claim(store, *, scope=False):
    snapshot = store.snapshot()
    return store.claim_reconciliation(_recovery(snapshot, scope=scope), expected_snapshot=snapshot,
        reconciler_owner_ref="reconciler:owner", reconciler_lease_nonce="lease:reconciler")


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_exact_target_success_and_cleanup_are_bound_to_publication_permit(tmp_path, platform):
    store = _store(tmp_path, platform)
    receipt = record_cleanup(store, _LEASE).target_exit
    permit = _reserve(store, FinalizationKind.COMPLETED)
    reserved = store.snapshot()
    assert reserved.run_state is RunState.EVALUATING
    assert reserved.attempt_state is AttemptState.VALIDATING
    assert reserved.execution.reservation == permit
    assert reserved.execution.cleanup.target_exit == receipt
    assert permit.evidence_digest == reserved.execution.cleanup_digest
    with pytest.raises(RunControlConflictError):
        store.request_cancel()
    assert store.pending_commands() == ()
    assert not any(event["event_type"] == "run_completed" for event in store.events_since())
    terminal = _complete(store, permit)
    assert terminal.run_state is RunState.COMPLETED
    assert terminal.lease_nonce is None
    assert RunControlStore.open(store.path).snapshot() == terminal


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_unknown_tree_cannot_terminalize_or_admit_a_new_attempt(tmp_path, platform):
    store = _store(tmp_path, platform)
    before = store.snapshot()
    for kind in (FinalizationKind.COMPLETED, FinalizationKind.FAILED, FinalizationKind.INTERRUPTED):
        with pytest.raises(RunControlConflictError):
            _reserve(store, kind, failure_code="training.worker_failed" if kind is FinalizationKind.FAILED else None)
    _expire(store)
    snapshot = store.snapshot()
    with pytest.raises(RunControlConflictError):
        store.claim_reconciliation(_recovery(snapshot), expected_snapshot=snapshot,
            reconciler_owner_ref="reconciler:owner", reconciler_lease_nonce="lease:reconciler")
    with pytest.raises(RunControlConflictError):
        store.prepare_resume_attempt(attempt_id="attempt:next", checkpoint_ref="checkpoints/last.pt", checkpoint_digest=_DIGEST)
    assert store.snapshot().execution == before.execution
    assert store.snapshot().run_state is RunState.RUNNING


@pytest.mark.parametrize("field", ["cleanup_complete", "stdio_released", "reader_stopped"])
@pytest.mark.parametrize("unproven", [False, 1])
def test_cleanup_document_requires_each_exact_release_proof(field, unproven):
    document = ExecutionCleanupEvidence(None, None, None, None, True, True, True, None).to_document()
    document[field] = unproven
    with pytest.raises(ValueError):
        ExecutionCleanupEvidence.from_document(document)


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_live_startup_failure_before_admission_can_finish_but_crash_cannot(tmp_path, platform):
    store = _store(tmp_path, platform, admit=False, running=False)
    _expire(store)
    with pytest.raises(RunControlConflictError):
        _claim(store)
    with pytest.raises(RunControlConflictError):
        _reserve(store, FinalizationKind.FAILED, failure_code="training.runtime_not_ready")
    cleanup = record_cleanup(store, _LEASE, primary_failure="training.runtime_not_ready")
    assert cleanup.containment_digest is None and cleanup.activation_digest is None
    permit = _reserve(store, FinalizationKind.FAILED)
    assert permit.containment_digest is None
    with pytest.raises(RunControlConflictError):
        admit_execution(store, _LEASE)
    terminal = store.fail(permit, failure_code="training.runtime_not_ready")
    assert terminal.run_state is RunState.FAILED
    assert terminal.execution.cleanup_proven is True


def test_windows_raw_filetime_and_job_marker_cannot_be_substituted(tmp_path):
    store = _store(tmp_path, "windows", running=False)
    before = store.snapshot()
    original = before.execution.activation
    assert original.native_identity.birth.creation_time_ticks == 133400736001250001
    for native in (replace(original.native_identity, job_token="3" * 32),
                   replace(original.native_identity, birth=replace(original.native_identity.birth,
                       creation_time_ticks=133400736001250002))):
        with pytest.raises(RunControlConflictError):
            store.record_execution_activation(replace(original, native_identity=native), lease_nonce=_LEASE)
        receipt = WindowsProcessTreeExitReceipt(native, 0)
        evidence = ExecutionCleanupEvidence(before.execution.containment_digest, before.execution.activation_digest,
            receipt, None, True, True, True, None)
        with pytest.raises(RunControlConflictError):
            store.record_execution_cleanup(evidence, lease_nonce=_LEASE)
        assert store.snapshot() == before


@pytest.mark.parametrize("field", ["root_mount_id_unique", "group_inode"])
def test_linux_native_uint64_outside_canonical_profile_is_rejected_before_admission(tmp_path, field):
    store = _store(tmp_path, admit=False, running=False)
    snapshot = store.snapshot()
    nonce, unit = "3" * 32, "screph-" + "3" * 32 + ".scope"
    identity = LinuxScopeRecoveryIdentity(1, "1" * 32, "2" * 32, unit, "4" * 32, nonce,
        901, "/app.slice/" + unit, 555, 0, 42)
    with pytest.raises(ValueError):
        store.record_execution_containment(replace(identity, **{field: 1 << 63}),
            expected_snapshot=snapshot, lease_nonce=_LEASE)
    assert store.snapshot() == snapshot
    with pytest.raises(RunControlConflictError):
        store.mark_training_started(lease_nonce=_LEASE)


@pytest.mark.parametrize("status", ["nonzero", "unknown", "protocol_error"])
def test_completion_rejects_missing_or_failed_actual_target_status(tmp_path, status):
    store = _store(tmp_path)
    record_cleanup(store, _LEASE, exit_code=5 if status == "nonzero" else 0,
        receipt=status != "unknown", status_error="target_status_protocol_error" if status == "protocol_error" else None)
    before = store.snapshot()
    with pytest.raises(RunControlConflictError):
        _reserve(store, FinalizationKind.COMPLETED)
    assert store.snapshot() == before


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_pending_cancel_precedes_complete_and_forced_exit_remains_cancelled(tmp_path, platform):
    store = _store(tmp_path, platform)
    command = store.request_cancel()
    record_cleanup(store, _LEASE, exit_code=1, signal=9 if platform == "linux" else None)
    with pytest.raises(RunControlCancelPendingError) as rejected:
        _reserve(store, FinalizationKind.COMPLETED)
    assert rejected.value.command_id == command.command_id
    assert store.snapshot().execution.reservation is None
    store.accept_cancel(command.command_id, lease_nonce=_LEASE)
    permit = _reserve(store, FinalizationKind.CANCELLED)
    terminal = store.finish_cancel(command.command_id, permit)
    assert terminal.run_state is RunState.CANCELLED
    assert terminal.execution.primary_failure_code is None


def test_cancel_and_complete_reservation_have_one_sqlite_linearization_winner(tmp_path):
    store = _store(tmp_path)
    record_cleanup(store, _LEASE)
    observed = store.snapshot()
    rendezvous = threading.Barrier(2)

    def reserve():
        rendezvous.wait(timeout=5)
        try:
            return store.reserve_finalization(FinalizationKind.COMPLETED, expected_snapshot=observed, lease_nonce=_LEASE)
        except RunControlCancelPendingError as error:
            return error

    def cancel():
        rendezvous.wait(timeout=5)
        try:
            return store.request_cancel()
        except RunControlConflictError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        reserve_task, cancel_task = pool.submit(reserve), pool.submit(cancel)
        reservation, command = reserve_task.result(timeout=10), cancel_task.result(timeout=10)
    snapshot = store.snapshot()
    if isinstance(reservation, RunControlCancelPendingError):
        assert reservation.command_id == command.command_id
        assert snapshot.execution.reservation is None
        assert len(store.pending_commands()) == 1
    else:
        assert isinstance(command, RunControlConflictError)
        assert snapshot.execution.reservation == reservation
        assert store.pending_commands() == ()


@pytest.mark.parametrize("primary", ["training.worker_failed", "target_status_protocol_error"])
def test_cancel_does_not_mask_primary_execution_failure(tmp_path, primary):
    store = _store(tmp_path)
    command = store.request_cancel()
    store.accept_cancel(command.command_id, lease_nonce=_LEASE)
    record_cleanup(store, _LEASE, exit_code=1,
        primary_failure=primary if primary.startswith("training.") else None,
        status_error=primary if primary.startswith("target_") else None)
    with pytest.raises(RunControlPrimaryFailureError) as rejected:
        _reserve(store, FinalizationKind.CANCELLED)
    assert rejected.value.failure_code == primary
    permit = _reserve(store, FinalizationKind.FAILED)
    terminal = store.fail(permit, failure_code=primary)
    assert terminal.run_state is RunState.FAILED
    assert terminal.execution.primary_failure_code == primary


def test_snapshot_cas_includes_heartbeat_revision_and_expiry_but_ttl_does_not_revoke_permit(tmp_path):
    store = _store(tmp_path)
    record_cleanup(store, _LEASE)
    stale = store.snapshot()
    store.heartbeat(lease_nonce=_LEASE)
    current = store.snapshot()
    assert current.attempt_revision == stale.attempt_revision
    assert current.lease_revision != stale.lease_revision
    with pytest.raises(RunControlConflictError):
        store.reserve_finalization(FinalizationKind.COMPLETED, expected_snapshot=stale, lease_nonce=_LEASE)
    permit = _reserve(store, FinalizationKind.COMPLETED)
    _expire(store)
    assert _complete(store, permit).run_state is RunState.COMPLETED


def test_recovery_claim_cas_rejects_lease_renewal_and_live_or_reconciler_takeover(tmp_path):
    store = _store(tmp_path)
    record_cleanup(store, _LEASE)
    _expire(store)
    stale = store.snapshot()
    store.heartbeat(lease_nonce=_LEASE)
    for snapshot in (stale, store.snapshot()):
        with pytest.raises(RunControlConflictError):
            store.claim_reconciliation(_recovery(snapshot), expected_snapshot=snapshot,
                reconciler_owner_ref="reconciler:owner", reconciler_lease_nonce="lease:reconciler")
    _expire(store)
    _claim(store)
    _expire(store, "lease:reconciler")
    snapshot = store.snapshot()
    with pytest.raises(RunControlConflictError):
        store.claim_reconciliation(_recovery(snapshot), expected_snapshot=snapshot,
            reconciler_owner_ref="reconciler:other", reconciler_lease_nonce="lease:other")
    assert store.snapshot() == snapshot


def test_recovery_revokes_complete_permit_before_interruption_and_resume(tmp_path):
    store = _store(tmp_path)
    old = completion_permit(store, _LEASE)
    _expire(store)
    claimed = _claim(store)
    assert claimed.execution.reservation is None
    with pytest.raises(RunControlConflictError):
        _complete(store, old)
    permit = store.reserve_finalization(FinalizationKind.INTERRUPTED, expected_snapshot=claimed,
        lease_nonce="lease:reconciler")
    store.finish_interruption(permit, reason="process_missing", last_checkpoint_ref="checkpoints/last.pt",
        last_checkpoint_digest=_DIGEST, checkpoint_epoch=2)
    resumed = store.prepare_resume_attempt(attempt_id="attempt:next", checkpoint_ref="checkpoints/last.pt", checkpoint_digest=_DIGEST)
    assert resumed.run_state is RunState.QUEUED
    assert resumed.execution.containment is None and resumed.execution.cleanup is None
    with pytest.raises(RunControlConflictError):
        _complete(store, old)


def test_failed_reservation_cause_survives_takeover_and_cannot_become_interrupted(tmp_path):
    store = _store(tmp_path)
    record_cleanup(store, _LEASE)
    old = _reserve(store, FinalizationKind.FAILED, failure_code="training.output_integrity_failed")
    _expire(store)
    claimed = _claim(store)
    assert claimed.execution.primary_failure_code == "training.output_integrity_failed"
    with pytest.raises(RunControlPrimaryFailureError):
        store.reserve_finalization(FinalizationKind.INTERRUPTED, expected_snapshot=claimed, lease_nonce="lease:reconciler")
    with pytest.raises(RunControlConflictError):
        store.fail(old, failure_code="training.output_integrity_failed")
    permit = store.reserve_finalization(FinalizationKind.FAILED, expected_snapshot=claimed, lease_nonce="lease:reconciler")
    assert store.fail(permit, failure_code="training.output_integrity_failed").run_state is RunState.FAILED


def test_publication_failure_downgrades_using_original_complete_permit(tmp_path):
    store = _store(tmp_path)
    permit = completion_permit(store, _LEASE)
    failed = store.fail(permit, failure_code="training.output_integrity_failed")
    assert failed.run_state is RunState.FAILED
    assert failed.execution.reservation == permit
    assert failed.execution.primary_failure_code == "training.output_integrity_failed"
    assert not any(event["event_type"] == "run_completed" for event in store.events_since())


def test_missing_accepted_evidence_digest_cannot_become_a_valid_permit(tmp_path):
    store = _store(tmp_path)
    permit = completion_permit(store, _LEASE)
    malformed = replace(permit, evidence_digest=None)
    before = store.snapshot()
    with pytest.raises(ValueError):
        replace(before.execution, reservation=malformed)
    with pytest.raises(RunControlConflictError):
        _complete(store, malformed)
    encoded = canonical_json_bytes(malformed.to_document())
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE execution_ownership SET reservation_payload = ?, reservation_sha256 = ?",
            (sqlite3.Binary(encoded), sha256_bytes(encoded)))
    with pytest.raises(RunControlStoreError):
        store.snapshot()
    with pytest.raises(RunControlStoreError):
        RunControlStore.open(store.path)


def test_online_snapshot_keeps_canonical_ownership_and_revision_evidence(tmp_path):
    store = _store(tmp_path)
    record_cleanup(store, _LEASE)
    before = store.snapshot()
    bundle = export_training_run_snapshot(store.path, tmp_path / "copied")
    copied = RunControlStore.open(bundle.database_path).snapshot()
    manifest = json.loads(Path(bundle.manifest_path).read_text(encoding="utf-8"))
    assert manifest["format"] == "screph.image-training-run-snapshot.v3"
    assert manifest["execution_revision"] == before.execution.revision
    assert manifest["lease_revision"] == before.lease_revision
    assert copied.execution == before.execution
    assert copied.worker_identity == before.worker_identity
    assert copied.lease_revision == before.lease_revision
