"""Detached, Qt-free supervisor for one image-training attempt."""

from __future__ import annotations

if __name__ == "__main__":  # before every other project import: a loaded module cannot be replaced
    try:
        from runtime.program_changes.startup import activate_worker
    except ModuleNotFoundError:
        pass  # the installed worker package has no received changes
    else:
        activate_worker()

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
import sys
from typing import Mapping, Sequence

import psutil

from project_core import (
    ArtifactStore,
    canonical_json_bytes,
    parse_canonical_json_bytes,
)
from training_experiments.result_publication import (
    TrainingResultPublicationRequest,
    publish_training_result,
    training_result_publication_request_from_document,
    training_result_publication_request_to_document,
)
from training_experiments.training_output_verification import (
    TRAINING_OUTPUT_VERIFICATION_NAME,
)
from training_experiments.model_catalog import (
    TORCHVISION_BACKEND_REF,
    ULTRALYTICS_BACKEND_REF,
)

from .contracts import ProcessIdentity, WindowsProcessBirth, validate_stable_identifier
from .execution_contracts import FinalizationKind
from .store import RunControlCancelPendingError, RunControlConflictError, RunControlStore
from .worker_execution import TrainingWorkerExecutionError, execute_training_worker

TRAINING_SUPERVISOR_SPEC_FORMAT = "screph.image-training-supervisor.v2"
MAX_SUPERVISOR_SPEC_BYTES = 1024 * 1024

_WORKER_MODULES = {
    (
        "classification.single_label.v1",
        TORCHVISION_BACKEND_REF,
    ): "training_experiments.classification_worker",
    (
        "detection.axis_aligned_boxes.v1",
        TORCHVISION_BACKEND_REF,
    ): "training_experiments.detection_worker",
    (
        "detection.axis_aligned_boxes.v1",
        ULTRALYTICS_BACKEND_REF,
    ): "training_experiments.ultralytics_detection_worker",
    (
        "segmentation.instance_masks.v1",
        TORCHVISION_BACKEND_REF,
    ): "training_experiments.segmentation_worker",
    (
        "segmentation.instance_masks.v1",
        ULTRALYTICS_BACKEND_REF,
    ): "training_experiments.ultralytics_segmentation_worker",
}


class TrainingSupervisorError(RuntimeError):
    def __init__(self, message: str, *, failure_code: str) -> None:
        super().__init__(message)
        self.failure_code = failure_code


@dataclass(frozen=True, slots=True)
class TrainingSupervisorSpec:
    control_database_path: str
    worker_spec_path: str
    attempt_id: str
    launch_nonce: str
    lease_nonce: str
    max_wall_seconds: int
    publication: TrainingResultPublicationRequest
    launch_mode: str = "detached"

    def __post_init__(self) -> None:
        if (
            type(self.max_wall_seconds) is not int
            or not 1 <= self.max_wall_seconds <= 7 * 24 * 60 * 60
        ):
            raise ValueError("max_wall_seconds must be in 1..604800")
        worker_key = (self.publication.task_ref, self.publication.backend_ref)
        if worker_key not in _WORKER_MODULES:
            raise ValueError(
                "Unsupported image-training task/backend: "
                f"{self.publication.task_ref}, {self.publication.backend_ref}"
            )
        if self.launch_mode not in {"detached", "attached"}:
            raise ValueError("Training supervisor launch_mode is invalid")

    def to_document(self) -> dict[str, object]:
        publication = self.publication
        return {
            "format": TRAINING_SUPERVISOR_SPEC_FORMAT,
            "control_database_path": self.control_database_path,
            "worker_spec_path": self.worker_spec_path,
            "attempt_id": self.attempt_id,
            "launch_nonce": self.launch_nonce,
            "lease_nonce": self.lease_nonce,
            "max_wall_seconds": self.max_wall_seconds,
            "launch_mode": self.launch_mode,
            "publication": training_result_publication_request_to_document(publication),
        }

    @classmethod
    def from_document(cls, document: Mapping[str, object]) -> TrainingSupervisorSpec:
        if document.get("format") != TRAINING_SUPERVISOR_SPEC_FORMAT:
            raise ValueError("Unsupported training-supervisor spec format")
        expected = {
            "format",
            "control_database_path",
            "worker_spec_path",
            "attempt_id",
            "launch_nonce",
            "lease_nonce",
            "max_wall_seconds",
            "launch_mode",
            "publication",
        }
        if set(document) != expected:
            raise ValueError("Training-supervisor spec fields differ")
        publication = document.get("publication")
        if not isinstance(publication, Mapping):
            raise ValueError("Training-supervisor publication context is missing")

        def text(source: Mapping[str, object], field: str) -> str:
            value = source.get(field)
            if type(value) is not str or not value:
                raise ValueError(f"Training-supervisor spec is missing {field}")
            return value

        return cls(
            control_database_path=text(document, "control_database_path"),
            worker_spec_path=text(document, "worker_spec_path"),
            attempt_id=text(document, "attempt_id"),
            launch_nonce=text(document, "launch_nonce"),
            lease_nonce=text(document, "lease_nonce"),
            max_wall_seconds=_required_int(document, "max_wall_seconds"),
            publication=training_result_publication_request_from_document(publication),
            launch_mode=text(document, "launch_mode"),
        )


def attempt_spec_paths(
    work_dir: str | Path,
    attempt_id: str,
) -> tuple[Path, Path]:
    root = Path(work_dir).resolve(strict=True)
    stable_attempt_id = validate_stable_identifier(
        attempt_id,
        field_name="attempt_id",
    )
    token = hashlib.sha256(stable_attempt_id.encode("utf-8")).hexdigest()[:20]
    return (
        root / f"worker-spec-{token}.json",
        root / f"supervisor-spec-{token}.json",
    )


def write_supervisor_spec(path: str | Path, spec: TrainingSupervisorSpec) -> Path:
    destination = Path(path).resolve(strict=False)
    destination.write_bytes(canonical_json_bytes(spec.to_document()))
    return destination.resolve(strict=True)


def read_supervisor_spec(path: str | Path) -> TrainingSupervisorSpec:
    spec_path = Path(path).resolve(strict=True)
    document = parse_canonical_json_bytes(
        spec_path.read_bytes(),
        max_bytes=MAX_SUPERVISOR_SPEC_BYTES,
    )
    if not isinstance(document, Mapping):
        raise ValueError("Training-supervisor spec must be an object")
    spec = TrainingSupervisorSpec.from_document(document)
    work_dir = Path(spec.publication.work_dir).resolve(strict=True)
    for field, value in (
        ("control_database_path", spec.control_database_path),
        ("worker_spec_path", spec.worker_spec_path),
    ):
        resolved = Path(value).resolve(strict=True)
        if resolved.parent != work_dir:
            raise ValueError(f"{field} must be inside the exact run directory")
    if spec_path.parent != work_dir:
        raise ValueError("Supervisor spec must be inside the exact run directory")
    return spec


def run_supervisor(
    spec_path: str | Path,
    *,
    owner_activation_token: str | None = None,
) -> int:
    """Execute one attempt and persist all authoritative lifecycle changes."""

    # Verify the GUI owner's nonce before touching the filesystem.  This is a
    # security invariant: a supervisor launched by an unrelated process must
    # not read the spec or open the control database.  If the token is wrong,
    # the process exits with code 1 and the run stays in QUEUED; the reconciler
    # will call fail_before_activation after ACTIVATION_TIMEOUT_SECONDS (30 s).
    if owner_activation_token is not None:
        _await_owner_activation(owner_activation_token)
    spec = read_supervisor_spec(spec_path)
    store = RunControlStore.open(spec.control_database_path)
    snapshot = store.snapshot()
    if (
        snapshot.run_id != spec.publication.run_id
        or snapshot.attempt_id != spec.attempt_id
        or snapshot.spec_ref != spec.publication.experiment_spec_ref
        or snapshot.spec_digest != spec.publication.experiment_spec_digest
    ):
        raise TrainingSupervisorError(
            "Run-control identity does not match the supervisor spec",
            failure_code="training.spec_invalid",
        )

    identity = _supervisor_identity(spec)
    store.activate_supervisor(
        identity,
        lease_nonce=spec.lease_nonce,
        owner_id=f"supervisor:{spec.launch_nonce}",
    )
    try:
        _execute_worker(spec, store)
    except Exception as error:
        failure = error if isinstance(error, (TrainingSupervisorError, TrainingWorkerExecutionError)) else TrainingSupervisorError(
            str(error) or type(error).__name__, failure_code="training.worker_failed",
        )
        try:
            _publish_failure(store, spec, failure)
        except Exception as finalization_error:
            # In particular, unknown tree cleanup cannot release the lease or
            # grant another attempt. Recovery must inspect the original owner.
            print(f"Training finalization is unconfirmed: {finalization_error}", file=sys.stderr, flush=True)
        print(str(failure), file=sys.stderr, flush=True)
        return 1
    return 0


def _execute_worker(spec: TrainingSupervisorSpec, store: RunControlStore) -> None:
    result = execute_training_worker(
        spec, store,
        worker_module=_WORKER_MODULES[(spec.publication.task_ref, spec.publication.backend_ref)],
    )
    if result.cancel_command_id is not None:
        _finish_cancel(store, spec, result.cancel_command_id)
        return
    work_dir = Path(spec.publication.work_dir).resolve(strict=True)
    _validate_completed_event(result.completed_event, work_dir)
    try:
        reservation = store.reserve_finalization(
            FinalizationKind.COMPLETED, expected_snapshot=store.snapshot(), lease_nonce=spec.lease_nonce,
        )
    except RunControlCancelPendingError as error:
        # Cancel committed before this reservation wins. Nothing has been
        # published, and the original tree/reader/stdio are already released.
        if any(command.command_id == error.command_id for command in store.pending_commands()):
            store.accept_cancel(error.command_id, lease_nonce=spec.lease_nonce)
        _finish_cancel(store, spec, error.command_id)
        return
    try:
        published = publish_training_result(spec.publication)
    except Exception as error:
        raise TrainingSupervisorError(
            str(error) or "Training output publication failed",
            failure_code="training.output_integrity_failed",
        ) from error
    store.complete(
        reservation,
        output_manifest_ref=published.output_manifest_ref,
        output_manifest_digest=published.output_manifest_digest,
    )


def _finish_cancel(store, spec, command_id):
    reservation = store.reserve_finalization(
        FinalizationKind.CANCELLED, expected_snapshot=store.snapshot(), lease_nonce=spec.lease_nonce,
    )
    store.finish_cancel(command_id, reservation)


def _supervisor_identity(spec: TrainingSupervisorSpec) -> ProcessIdentity:
    if sys.platform == "linux":
        from screph_process.linux_process_identity import capture_current_process_birth

        birth = capture_current_process_birth()
    elif os.name == "nt":
        birth = WindowsProcessBirth(
            pid=os.getpid(),
            process_create_time=psutil.Process(os.getpid()).create_time(),
        )
    else:
        raise TrainingSupervisorError(
            "Training process identity is unsupported on this platform",
            failure_code="training.platform_unsupported",
        )
    return ProcessIdentity(
        birth=birth,
        launch_nonce=spec.launch_nonce,
        attempt_id=spec.attempt_id,
    )


def _validate_completed_event(event: Mapping[str, object], work_dir: Path) -> None:
    try:
        checkpoint_path = Path(
            str(event.get("checkpoint_path") or "")
        ).resolve(strict=True)
        metrics_path = Path(str(event.get("metrics_path") or "")).resolve(
            strict=True
        )
        verification_path = Path(
            str(event.get("verification_path") or "")
        ).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise TrainingSupervisorError(
            "ML worker completion artifacts are missing or unreadable",
            failure_code="training.output_integrity_failed",
        ) from error
    if (
        checkpoint_path != work_dir / "best-model.pt"
        or metrics_path != work_dir / "metrics.json"
        or verification_path != work_dir / TRAINING_OUTPUT_VERIFICATION_NAME
    ):
        raise TrainingSupervisorError(
            "ML worker completion paths do not match the run directory",
            failure_code="training.output_integrity_failed",
        )


def _publish_failure(
    store: RunControlStore,
    spec: TrainingSupervisorSpec,
    error: TrainingSupervisorError | TrainingWorkerExecutionError,
) -> None:
    snapshot = store.snapshot()
    if snapshot.is_terminal:
        return
    reservation = snapshot.execution.reservation
    if reservation is None:
        reservation = store.reserve_finalization(
            FinalizationKind.FAILED, expected_snapshot=snapshot,
            lease_nonce=spec.lease_nonce, failure_code=error.failure_code,
        )
    elif (reservation.lease_nonce != spec.lease_nonce
          or snapshot.lease_nonce != spec.lease_nonce
          or reservation.kind not in {FinalizationKind.COMPLETED, FinalizationKind.FAILED}):
        raise RunControlConflictError("Failure publication lacks the original finalization reservation")
    diagnostic_ref: str | None = None
    diagnostic_digest: str | None = None
    try:
        artifacts = ArtifactStore(
            Path(spec.publication.artifact_root).resolve(strict=True)
        )
        diagnostic = artifacts.write_json(
            f"experiments/runs/{spec.publication.run_token}/diagnostics/supervisor-failure.json",
            {
                "format": "screph.training-supervisor-diagnostic.v1",
                "run_id": spec.publication.run_id,
                "failure_code": error.failure_code,
                "message": str(error)[:4000],
                "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            },
            producer="training_experiments.run_control.supervisor",
        )
        diagnostic_ref = diagnostic.artifact_ref
        diagnostic_digest = diagnostic.content_sha256
    except Exception:
        diagnostic_ref = None
        diagnostic_digest = None
    store.fail(
        reservation,
        failure_code=error.failure_code,
        diagnostic_ref=diagnostic_ref,
        diagnostic_digest=diagnostic_digest,
    )


def _await_owner_activation(token: str) -> None:
    if not token or "\n" in token or "\r" in token:
        raise ValueError("Supervisor owner activation token is invalid")
    expected = (token + "\n").encode("utf-8")
    received = sys.stdin.buffer.readline(len(expected) + 1)
    if received != expected:
        raise TrainingSupervisorError(
            "Training supervisor was not activated by its GUI owner",
            failure_code="training.worker_failed",
        )


def _required_int(source: Mapping[str, object], field: str) -> int:
    value = source.get(field)
    if type(value) is not int:
        raise ValueError(f"Training-supervisor {field} must be int")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--owner-activation-token")
    args = parser.parse_args(argv)
    try:
        return run_supervisor(
            args.spec,
            owner_activation_token=args.owner_activation_token,
        )
    except Exception as error:
        print(str(error) or type(error).__name__, file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "MAX_SUPERVISOR_SPEC_BYTES",
    "TRAINING_SUPERVISOR_SPEC_FORMAT",
    "TrainingSupervisorError",
    "TrainingSupervisorSpec",
    "attempt_spec_paths",
    "read_supervisor_spec",
    "run_supervisor",
    "write_supervisor_spec",
]
