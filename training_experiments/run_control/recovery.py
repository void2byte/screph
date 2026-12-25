"""Qt-free reconciliation of an expired image-training supervisor lease."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
import os
from pathlib import Path
from uuid import uuid4

import psutil

from project_core import ArtifactStore, validate_utc_timestamp
from training_experiments.resume_checkpoint import (
    load_resume_checkpoint_metadata,
)

from .contracts import LinuxProcessBirth, ProcessIdentity, RunState, WindowsProcessBirth
from .execution_contracts import ExecutionRecoveryEvidence, FinalizationKind
from .store import RunControlConflictError, RunControlSnapshot, RunControlStore
from .supervisor import TrainingSupervisorSpec

ACTIVATION_TIMEOUT_SECONDS = 30

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ResumeCheckpointEvidence:
    artifact_ref: str
    content_sha256: str
    completed_epoch: int
    total_epochs: int


@dataclass(frozen=True, slots=True)
class RunReconciliationResult:
    status: str
    snapshot: RunControlSnapshot
    checkpoint: ResumeCheckpointEvidence | None = None


def reconcile_expired_supervisor(
    store: RunControlStore,
    spec: TrainingSupervisorSpec,
    *,
    now: datetime | None = None,
) -> RunReconciliationResult:
    """Claim exact absence and original-tree cleanup before publishing artifacts."""

    snapshot = store.snapshot()
    _require_matching_spec(snapshot, spec)
    if snapshot.run_state is RunState.INTERRUPTED:
        return RunReconciliationResult(
            "interrupted",
            snapshot,
            interrupted_checkpoint_evidence(store, spec),
        )
    if snapshot.is_terminal:
        return RunReconciliationResult("terminal", snapshot)
    if snapshot.execution.recovery is not None:
        # A previous claim belongs to a reconciler, not the old supervisor.
        # Without that reconciler's own birth proof, neither TTL nor the old
        # supervisor's absence permits another takeover or permit reuse.
        return RunReconciliationResult("supervisor_unreachable", snapshot)
    identity = snapshot.process_identity
    if identity is None or snapshot.lease_nonce is None:
        return _reconcile_unactivated_attempt(
            store,
            spec,
            snapshot,
            observed_at=(now or datetime.now(UTC)).astimezone(UTC),
        )
    lease_expiry = _parse_utc(snapshot.lease_expires_at)
    observed_at = (now or datetime.now(UTC)).astimezone(UTC)
    if observed_at < lease_expiry:
        return RunReconciliationResult("active", snapshot)

    process_status, _supervisor_process = _exact_process(identity)
    if process_status == "unreachable":
        return RunReconciliationResult("supervisor_unreachable", snapshot)
    if process_status == "exact":
        # The original supervisor remains observable; an expired heartbeat
        # alone never gives the reconciler ownership of its attempt.
        return RunReconciliationResult("active", snapshot)

    evidence = _recovery_evidence(snapshot, identity)
    if evidence is None:
        return RunReconciliationResult("supervisor_unreachable", snapshot)

    reconciler_nonce = f"lease:reconcile:{uuid4().hex}"
    try:
        claimed = store.claim_reconciliation(
            evidence,
            expected_snapshot=snapshot,
            reconciler_owner_ref="reconciler:desktop",
            reconciler_lease_nonce=reconciler_nonce,
        )
        failure_code = claimed.execution.primary_failure_code
        if failure_code is not None:
            reservation = store.reserve_finalization(
                FinalizationKind.FAILED,
                expected_snapshot=claimed,
                lease_nonce=reconciler_nonce,
                failure_code=failure_code,
            )
        else:
            reservation = store.reserve_finalization(
                FinalizationKind.INTERRUPTED,
                expected_snapshot=claimed,
                lease_nonce=reconciler_nonce,
            )
    except RunControlConflictError:
        return _fresh_after_conflict(store)

    if failure_code is not None:
        try:
            failed = store.fail(reservation, failure_code=failure_code)
        except RunControlConflictError:
            return _fresh_after_conflict(store)
        return RunReconciliationResult("terminal", failed)

    checkpoint = None
    try:
        checkpoint = _publish_local_checkpoint(store, spec, claimed)
    except Exception:
        logger.exception(
            "Resume checkpoint publication failed; interrupting without resume evidence"
        )
    try:
        interrupted = store.finish_interruption(
            reservation,
            reason="process_missing",
            last_checkpoint_ref=(
                checkpoint.artifact_ref if checkpoint is not None else None
            ),
            last_checkpoint_digest=(
                checkpoint.content_sha256 if checkpoint is not None else None
            ),
            checkpoint_epoch=(
                checkpoint.completed_epoch if checkpoint is not None else None
            ),
        )
    except RunControlConflictError:
        # An artifact may exist, but a failed terminal CAS makes neither it nor
        # this obsolete permit authoritative evidence for resuming the run.
        return _fresh_after_conflict(store)
    return RunReconciliationResult("interrupted", interrupted, checkpoint)


def _recovery_evidence(
    snapshot: RunControlSnapshot,
    identity: ProcessIdentity,
) -> ExecutionRecoveryEvidence | None:
    execution = snapshot.execution
    if execution.cleanup is not None:
        # The store has already validated all live-owner, stdio and reader
        # proof and its exact containment/activation binding.
        return ExecutionRecoveryEvidence(
            identity, True, execution.containment_digest, None,
        )
    if type(identity.birth) is not LinuxProcessBirth:
        # Root PID absence and reopening a named Windows Job cannot establish
        # cleanup of the original Job after its original handles were lost.
        return None

    from screph_process.linux_scope_recovery import (
        LinuxScopeRecoveryIdentity,
        LinuxScopeRecoveryResult,
        probe_recovery_identity,
    )

    containment = execution.containment
    if type(containment) is not LinuxScopeRecoveryIdentity:
        return None
    try:
        result = probe_recovery_identity(containment)
    except Exception:
        logger.exception("Original Linux scope cleanup observation failed")
        return None
    if type(result) is not LinuxScopeRecoveryResult or result.cleanup_complete is not True:
        return None
    return ExecutionRecoveryEvidence(
        identity, True, execution.containment_digest, result,
    )


def _fresh_after_conflict(store: RunControlStore) -> RunReconciliationResult:
    snapshot = store.snapshot()
    if snapshot.run_state is RunState.INTERRUPTED:
        status = "interrupted"
    elif snapshot.is_terminal:
        status = "terminal"
    else:
        status = "supervisor_unreachable"
    # Do not inspect or publish artifacts for a stale attempt or old permit.
    return RunReconciliationResult(status, snapshot)


def _reconcile_unactivated_attempt(
    store: RunControlStore,
    spec: TrainingSupervisorSpec,
    snapshot: RunControlSnapshot,
    *,
    observed_at: datetime,
) -> RunReconciliationResult:
    deadline = _parse_utc(snapshot.attempt_created_at) + timedelta(
        seconds=ACTIVATION_TIMEOUT_SECONDS
    )
    identity = snapshot.process_identity
    if identity is not None:
        process_status, _process = _exact_process(identity)
        if process_status == "unreachable":
            return RunReconciliationResult("supervisor_unreachable", snapshot)
        if process_status == "exact" and observed_at < deadline:
            return RunReconciliationResult("awaiting_activation", snapshot)
        if process_status == "exact":
            return RunReconciliationResult("supervisor_unreachable", snapshot)
    elif observed_at < deadline:
        return RunReconciliationResult("awaiting_activation", snapshot)

    if snapshot.resume_checkpoint_ref is not None:
        try:
            interrupted = store.abort_resume_before_activation(
                expected_snapshot=snapshot,
                reconciler_lease_nonce=f"lease:reconcile:{uuid4().hex}",
                owner_id="reconciler:desktop",
            )
        except RunControlConflictError:
            return _fresh_after_conflict(store)
        return RunReconciliationResult(
            "interrupted",
            interrupted,
            interrupted_checkpoint_evidence(store, spec),
        )
    try:
        terminal = store.fail_before_activation(
            expected_snapshot=snapshot,
            failure_code="training.supervisor_activation_failed",
            reconciler_lease_nonce=f"lease:reconcile:{uuid4().hex}",
            owner_id="reconciler:desktop",
        )
    except RunControlConflictError:
        return _fresh_after_conflict(store)
    return RunReconciliationResult("terminal", terminal)


def _exact_process(identity: ProcessIdentity) -> tuple[str, psutil.Process | None]:
    if not isinstance(identity.birth, WindowsProcessBirth):
        return _linux_process_status(identity), None
    if os.name != "nt":
        # Portable snapshots carry their origin platform; a coincidentally
        # matching PID on another platform is not the original process.
        return "unreachable", None
    try:
        process = psutil.Process(identity.pid)
        created_at = float(process.create_time())
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return "absent", None
    except psutil.AccessDenied:
        return "unreachable", None
    if abs(created_at - identity.birth.process_create_time) > 0.01:
        return "absent", None
    return "exact", process


def _linux_process_status(identity: ProcessIdentity) -> str:
    from screph_process.linux_process_identity import (
        LinuxProcessBirthState,
        probe_process_birth,
    )

    result = probe_process_birth(identity.birth)
    if result.state is LinuxProcessBirthState.MATCHED:
        return "exact"
    if result.state is LinuxProcessBirthState.ABSENT:
        return "absent"
    return "unreachable"


def interrupted_checkpoint_evidence(
    store: RunControlStore,
    spec: TrainingSupervisorSpec,
) -> ResumeCheckpointEvidence | None:
    """Resolve the exact checkpoint named by the latest interruption event."""

    interrupted_ref: str | None = None
    checkpoint_payloads: list[dict[str, object]] = []
    for event in store.events_since():
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        if event.get("event_type") == "checkpoint_published":
            checkpoint_payloads.append(payload)
        elif event.get("event_type") == "run_interrupted":
            value = payload.get("last_checkpoint_ref")
            interrupted_ref = str(value) if type(value) is str and value else None
    if interrupted_ref is None:
        return None
    for payload in reversed(checkpoint_payloads):
        if payload.get("artifact_ref") != interrupted_ref:
            continue
        digest = str(payload.get("content_sha256") or "")
        epoch = payload.get("epoch")
        if type(epoch) is not int:
            continue
        artifacts = ArtifactStore(
            Path(spec.publication.artifact_root).resolve(strict=True)
        )
        if artifacts.current_digest(interrupted_ref) != digest:
            return None
        return ResumeCheckpointEvidence(
            artifact_ref=interrupted_ref,
            content_sha256=digest,
            completed_epoch=epoch,
            total_epochs=spec.publication.epochs,
        )
    return None


def _publish_local_checkpoint(
    store: RunControlStore,
    spec: TrainingSupervisorSpec,
    snapshot: RunControlSnapshot,
) -> ResumeCheckpointEvidence | None:
    work_dir = Path(spec.publication.work_dir).resolve(strict=True)
    try:
        metadata = load_resume_checkpoint_metadata(
            output_dir=work_dir,
            attempt_id=snapshot.attempt_id,
            expected_task_ref=spec.publication.task_ref,
            expected_run_id=snapshot.run_id,
            expected_experiment_spec_ref=snapshot.spec_ref,
            expected_experiment_spec_digest=snapshot.spec_digest,
        )
    except (FileNotFoundError, ValueError):
        previous = interrupted_checkpoint_evidence(store, spec)
        if (
            previous is not None
            and snapshot.resume_checkpoint_ref == previous.artifact_ref
            and snapshot.resume_checkpoint_digest == previous.content_sha256
        ):
            return previous
        return None

    artifact_ref = (
        f"experiments/runs/{spec.publication.run_token}/checkpoints/"
        f"{Path(metadata.checkpoint_path).name}"
    )
    artifacts = ArtifactStore(Path(spec.publication.artifact_root).resolve(strict=True))
    current_digest = artifacts.current_digest(artifact_ref)
    if current_digest is None:
        record = artifacts.write_file(
            artifact_ref,
            metadata.checkpoint_path,
            expected_source_digest=metadata.checkpoint_digest,
            media_type="application/octet-stream",
            file_ext="pt",
            producer="training_experiments.run_control.recovery",
            metadata={
                "run_id": snapshot.run_id,
                "attempt_id": snapshot.attempt_id,
                "completed_epoch": metadata.completed_epoch,
            },
        )
        current_digest = record.content_sha256
    if current_digest != metadata.checkpoint_digest:
        raise RuntimeError("Published resume checkpoint digest changed")
    return ResumeCheckpointEvidence(
        artifact_ref=artifact_ref,
        content_sha256=current_digest,
        completed_epoch=metadata.completed_epoch,
        total_epochs=metadata.total_epochs,
    )


def _require_matching_spec(
    snapshot: RunControlSnapshot,
    spec: TrainingSupervisorSpec,
) -> None:
    if (
        snapshot.run_id != spec.publication.run_id
        or snapshot.attempt_id != spec.attempt_id
        or snapshot.spec_ref != spec.publication.experiment_spec_ref
        or snapshot.spec_digest != spec.publication.experiment_spec_digest
        or (
            snapshot.process_identity is not None
            and snapshot.process_identity.launch_nonce != spec.launch_nonce
        )
        or (
            snapshot.lease_nonce is not None
            and snapshot.execution.recovery is None
            and snapshot.lease_nonce != spec.lease_nonce
        )
    ):
        raise RuntimeError("Run-control identity does not match the supervisor spec")


def _parse_utc(value: str | None) -> datetime:
    text = validate_utc_timestamp(value)
    return datetime.fromisoformat(text[:-1] + "+00:00")


__all__ = [
    "ACTIVATION_TIMEOUT_SECONDS",
    "ResumeCheckpointEvidence",
    "RunReconciliationResult",
    "interrupted_checkpoint_evidence",
    "reconcile_expired_supervisor",
]
