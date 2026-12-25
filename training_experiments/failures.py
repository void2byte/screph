"""Stable failure catalog owned by experiment and training orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TrainingFailureCode(str, Enum):
    SPEC_INVALID = "training.spec_invalid"
    CAPABILITY_UNAVAILABLE = "training.capability_unavailable"
    FILESYSTEM_UNSAFE = "training.filesystem_unsafe"
    STALE_RUN_OWNER = "training.stale_run_owner"
    STALE_COMMAND = "training.stale_command"
    PROTOCOL_INCOMPATIBLE = "training.protocol_incompatible"
    PROCESS_IDENTITY_MISMATCH = "training.process_identity_mismatch"
    WORKER_FAILED = "training.worker_failed"
    WALL_TIME_EXCEEDED = "training.wall_time_exceeded"
    SUPERVISOR_INTERRUPTED = "training.supervisor_interrupted"
    RESUME_LAUNCH_FAILED = "training.resume_launch_failed"
    OUTPUT_INTEGRITY_FAILED = "training.output_integrity_failed"
    SNAPSHOT_FAILED = "training.snapshot_failed"
    RESUME_UNSUPPORTED = "training.resume_unsupported"


@dataclass(frozen=True, slots=True)
class TrainingFailureDefinition:
    code: TrainingFailureCode
    message_key: str
    retryable: bool
    safe_action_ids: tuple[str, ...]


TRAINING_FAILURES = {
    definition.code: definition
    for definition in (
        TrainingFailureDefinition(
            TrainingFailureCode.SPEC_INVALID,
            "training.error.spec_invalid",
            False,
            ("open_training_setup", "show_technical_details"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.CAPABILITY_UNAVAILABLE,
            "training.error.capability_unavailable",
            True,
            ("open_runtime_dependencies:training.runtime",),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.FILESYSTEM_UNSAFE,
            "training.error.filesystem_unsafe",
            False,
            ("save_local_copy", "show_technical_details"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.STALE_RUN_OWNER,
            "training.error.stale_run_owner",
            True,
            ("reconcile_run", "show_technical_details"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.STALE_COMMAND,
            "training.error.stale_command",
            True,
            ("refresh_run",),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.PROTOCOL_INCOMPATIBLE,
            "training.error.protocol_incompatible",
            False,
            ("show_technical_details",),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.PROCESS_IDENTITY_MISMATCH,
            "training.error.process_identity_mismatch",
            True,
            ("reconcile_run", "show_technical_details"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.WORKER_FAILED,
            "training.error.worker_failed",
            True,
            ("open_run_diagnostics", "retry"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.WALL_TIME_EXCEEDED,
            "training.error.wall_time_exceeded",
            True,
            ("open_training_setup", "retry"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.SUPERVISOR_INTERRUPTED,
            "training.error.supervisor_interrupted",
            True,
            ("resume", "open_run_diagnostics"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.RESUME_LAUNCH_FAILED,
            "training.error.resume_launch_failed",
            True,
            ("resume", "open_runtime_dependencies:ml.runtime"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.OUTPUT_INTEGRITY_FAILED,
            "training.error.output_integrity_failed",
            True,
            ("open_run_diagnostics", "show_technical_details"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.SNAPSHOT_FAILED,
            "training.error.snapshot_failed",
            True,
            ("retry", "open_run_diagnostics"),
        ),
        TrainingFailureDefinition(
            TrainingFailureCode.RESUME_UNSUPPORTED,
            "training.error.resume_unsupported",
            False,
            ("start_new_run", "open_run_diagnostics"),
        ),
    )
}


__all__ = [
    "TRAINING_FAILURES",
    "TrainingFailureCode",
    "TrainingFailureDefinition",
]
