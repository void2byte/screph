"""Epoch-boundary checkpoint metadata shared by image-training workers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
from typing import Mapping

from project_core import (
    canonical_json_bytes,
    parse_canonical_json_bytes,
    validate_artifact_ref,
    validate_sha256_digest,
    validate_utc_timestamp,
)
from training_experiments.run_control.contracts import validate_stable_identifier

RESUME_CHECKPOINT_FORMAT = "screph.image-training-resume-checkpoint.v2"
RESUME_CHECKPOINT_METADATA_FORMAT = (
    "screph.image-training-resume-checkpoint-metadata.v1"
)
MAX_RESUME_CHECKPOINT_METADATA_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class ResumeCheckpointMetadata:
    task_ref: str
    run_id: str
    attempt_id: str
    experiment_spec_ref: str
    experiment_spec_digest: str
    completed_epoch: int
    total_epochs: int
    checkpoint_path: str
    checkpoint_digest: str
    created_at: str


def _attempt_token(attempt_id: str) -> str:
    stable = validate_stable_identifier(attempt_id, field_name="attempt_id")
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()[:20]


def resume_checkpoint_paths(
    output_dir: str | Path,
    attempt_id: str,
) -> tuple[Path, Path]:
    root = Path(output_dir).resolve(strict=True)
    token = _attempt_token(attempt_id)
    return (
        root / f"resume-{token}.pt",
        root / f"resume-{token}.json",
    )


def sha256_file(path: str | Path) -> str:
    source = Path(path).resolve(strict=True)
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def write_resume_checkpoint_metadata(
    *,
    output_dir: str | Path,
    task_ref: str,
    run_id: str,
    attempt_id: str,
    experiment_spec_ref: str,
    experiment_spec_digest: str,
    completed_epoch: int,
    total_epochs: int,
) -> ResumeCheckpointMetadata:
    checkpoint_path, metadata_path = resume_checkpoint_paths(output_dir, attempt_id)
    if not checkpoint_path.is_file():
        raise FileNotFoundError(str(checkpoint_path))
    if (
        isinstance(completed_epoch, bool)
        or isinstance(total_epochs, bool)
        or not 1 <= int(completed_epoch) <= int(total_epochs)
    ):
        raise ValueError("resume checkpoint epoch is invalid")
    document = {
        "format": RESUME_CHECKPOINT_METADATA_FORMAT,
        "task_ref": validate_stable_identifier(task_ref, field_name="task_ref"),
        "run_id": validate_stable_identifier(run_id, field_name="run_id"),
        "attempt_id": validate_stable_identifier(
            attempt_id,
            field_name="attempt_id",
        ),
        "experiment_spec_ref": validate_artifact_ref(experiment_spec_ref),
        "experiment_spec_digest": validate_sha256_digest(experiment_spec_digest),
        "completed_epoch": int(completed_epoch),
        "total_epochs": int(total_epochs),
        "checkpoint_file": checkpoint_path.name,
        "checkpoint_digest": sha256_file(checkpoint_path),
        "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    temporary = metadata_path.with_suffix(".json.tmp")
    temporary.write_bytes(canonical_json_bytes(document))
    os.replace(temporary, metadata_path)
    return _metadata_from_document(document, checkpoint_path=checkpoint_path)


def load_resume_checkpoint_metadata(
    *,
    output_dir: str | Path,
    attempt_id: str,
    expected_task_ref: str,
    expected_run_id: str,
    expected_experiment_spec_ref: str,
    expected_experiment_spec_digest: str,
) -> ResumeCheckpointMetadata:
    checkpoint_path, metadata_path = resume_checkpoint_paths(output_dir, attempt_id)
    encoded = metadata_path.read_bytes()
    document = parse_canonical_json_bytes(
        encoded,
        max_bytes=MAX_RESUME_CHECKPOINT_METADATA_BYTES,
    )
    if not isinstance(document, Mapping):
        raise ValueError("resume checkpoint metadata must be an object")
    metadata = _metadata_from_document(document, checkpoint_path=checkpoint_path)
    expected = (
        validate_stable_identifier(expected_task_ref, field_name="task_ref"),
        validate_stable_identifier(expected_run_id, field_name="run_id"),
        validate_artifact_ref(expected_experiment_spec_ref),
        validate_sha256_digest(expected_experiment_spec_digest),
        validate_stable_identifier(attempt_id, field_name="attempt_id"),
    )
    actual = (
        metadata.task_ref,
        metadata.run_id,
        metadata.experiment_spec_ref,
        metadata.experiment_spec_digest,
        metadata.attempt_id,
    )
    if actual != expected:
        raise ValueError("resume checkpoint does not belong to this attempt")
    if sha256_file(checkpoint_path) != metadata.checkpoint_digest:
        raise ValueError("resume checkpoint digest does not match its bytes")
    return metadata


def _metadata_from_document(
    document: Mapping[str, object],
    *,
    checkpoint_path: Path,
) -> ResumeCheckpointMetadata:
    required = {
        "format",
        "task_ref",
        "run_id",
        "attempt_id",
        "experiment_spec_ref",
        "experiment_spec_digest",
        "completed_epoch",
        "total_epochs",
        "checkpoint_file",
        "checkpoint_digest",
        "created_at",
    }
    if set(document) != required or document.get("format") != (
        RESUME_CHECKPOINT_METADATA_FORMAT
    ):
        raise ValueError("unsupported resume checkpoint metadata")
    completed_epoch = document.get("completed_epoch")
    total_epochs = document.get("total_epochs")
    if (
        type(completed_epoch) is not int
        or type(total_epochs) is not int
        or not 1 <= completed_epoch <= total_epochs
    ):
        raise ValueError("resume checkpoint metadata has an invalid epoch")
    if document.get("checkpoint_file") != checkpoint_path.name:
        raise ValueError("resume checkpoint metadata names an unexpected file")
    created_at = validate_utc_timestamp(document.get("created_at"))
    return ResumeCheckpointMetadata(
        task_ref=validate_stable_identifier(
            document.get("task_ref"),
            field_name="task_ref",
        ),
        run_id=validate_stable_identifier(
            document.get("run_id"),
            field_name="run_id",
        ),
        attempt_id=validate_stable_identifier(
            document.get("attempt_id"),
            field_name="attempt_id",
        ),
        experiment_spec_ref=validate_artifact_ref(document.get("experiment_spec_ref")),
        experiment_spec_digest=validate_sha256_digest(
            document.get("experiment_spec_digest")
        ),
        completed_epoch=completed_epoch,
        total_epochs=total_epochs,
        checkpoint_path=str(checkpoint_path.resolve(strict=True)),
        checkpoint_digest=validate_sha256_digest(document.get("checkpoint_digest")),
        created_at=created_at,
    )


__all__ = [
    "MAX_RESUME_CHECKPOINT_METADATA_BYTES",
    "RESUME_CHECKPOINT_FORMAT",
    "RESUME_CHECKPOINT_METADATA_FORMAT",
    "ResumeCheckpointMetadata",
    "load_resume_checkpoint_metadata",
    "resume_checkpoint_paths",
    "sha256_file",
    "write_resume_checkpoint_metadata",
]
