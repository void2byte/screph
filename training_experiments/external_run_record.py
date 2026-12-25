"""Small local record used to reattach to an executor-owned training job."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
import os
from pathlib import Path
from typing import Mapping
from uuid import uuid4

from project_core import canonical_json_bytes, parse_canonical_json_bytes
from training_experiments.execution import TrainingExecutionRequest

EXTERNAL_RUN_RECORD_FORMAT = "screph.external-training-run-record.v1"
MAX_EXTERNAL_RUN_RECORD_BYTES = 256 * 1024
_STATES = frozenset(
    {"submitting", "active", "cancelling", "completed", "failed", "cancelled"}
)


@dataclass(frozen=True, slots=True)
class ExternalTrainingRunRecord:
    run_id: str
    run_token: str
    attempt_id: str
    bundle_id: str
    task_ref: str
    architecture: str
    epochs: int
    artifact_root: str
    local_bundle_path: str
    local_result_path: str
    submission_id: str
    execution: TrainingExecutionRequest
    state: str
    ray_status: str
    message: str
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        for field_name in (
            "run_id",
            "run_token",
            "attempt_id",
            "bundle_id",
            "task_ref",
            "architecture",
            "artifact_root",
            "local_bundle_path",
            "local_result_path",
            "submission_id",
            "created_at",
            "updated_at",
        ):
            value = getattr(self, field_name)
            if type(value) is not str or not value:
                raise ValueError(f"External run record is missing {field_name}")
        if type(self.ray_status) is not str or type(self.message) is not str:
            raise ValueError("External run record status text must be str")
        if self.execution.executor != "ray":
            raise ValueError("External run record requires the Ray executor")
        if self.state not in _STATES:
            raise ValueError("External run record state is invalid")
        if type(self.epochs) is not int or self.epochs < 1:
            raise ValueError("External run record epochs are invalid")

    @property
    def is_terminal(self) -> bool:
        return self.state in {"completed", "failed", "cancelled"}

    def with_status(
        self,
        *,
        state: str | None = None,
        ray_status: str | None = None,
        message: str | None = None,
    ) -> "ExternalTrainingRunRecord":
        return replace(
            self,
            state=self.state if state is None else state,
            ray_status=self.ray_status if ray_status is None else ray_status,
            message=self.message if message is None else str(message)[:8000],
            updated_at=_utc_now(),
        )

    def to_document(self) -> dict[str, object]:
        return {
            "format": EXTERNAL_RUN_RECORD_FORMAT,
            "run_id": self.run_id,
            "run_token": self.run_token,
            "attempt_id": self.attempt_id,
            "bundle_id": self.bundle_id,
            "task_ref": self.task_ref,
            "architecture": self.architecture,
            "epochs": self.epochs,
            "artifact_root": self.artifact_root,
            "local_bundle_path": self.local_bundle_path,
            "local_result_path": self.local_result_path,
            "submission_id": self.submission_id,
            "execution": self.execution.to_document(),
            "state": self.state,
            "ray_status": self.ray_status,
            "message": self.message,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_document(
        cls, document: Mapping[str, object]
    ) -> "ExternalTrainingRunRecord":
        expected = {
            "format",
            "run_id",
            "run_token",
            "attempt_id",
            "bundle_id",
            "task_ref",
            "architecture",
            "epochs",
            "artifact_root",
            "local_bundle_path",
            "local_result_path",
            "submission_id",
            "execution",
            "state",
            "ray_status",
            "message",
            "created_at",
            "updated_at",
        }
        if set(document) != expected or document.get("format") != (
            EXTERNAL_RUN_RECORD_FORMAT
        ):
            raise ValueError("External run record fields differ")
        return cls(
            run_id=_required_str(document["run_id"], "run_id"),
            run_token=_required_str(document["run_token"], "run_token"),
            attempt_id=_required_str(document["attempt_id"], "attempt_id"),
            bundle_id=_required_str(document["bundle_id"], "bundle_id"),
            task_ref=_required_str(document["task_ref"], "task_ref"),
            architecture=_required_str(document["architecture"], "architecture"),
            epochs=_required_int(document["epochs"], "epochs"),
            artifact_root=_required_str(document["artifact_root"], "artifact_root"),
            local_bundle_path=_required_str(
                document["local_bundle_path"], "local_bundle_path"
            ),
            local_result_path=_required_str(
                document["local_result_path"], "local_result_path"
            ),
            submission_id=_required_str(document["submission_id"], "submission_id"),
            execution=TrainingExecutionRequest.from_document(document["execution"]),
            state=_required_str(document["state"], "state"),
            ray_status=_required_str(document["ray_status"], "ray_status"),
            message=_required_str(document["message"], "message"),
            created_at=_required_str(document["created_at"], "created_at"),
            updated_at=_required_str(document["updated_at"], "updated_at"),
        )


def new_external_run_record(
    *,
    run_id: str,
    run_token: str,
    attempt_id: str,
    bundle_id: str,
    task_ref: str,
    architecture: str,
    epochs: int,
    artifact_root: str,
    local_bundle_path: str,
    local_result_path: str,
    submission_id: str,
    execution: TrainingExecutionRequest,
) -> ExternalTrainingRunRecord:
    now = _utc_now()
    return ExternalTrainingRunRecord(
        run_id=run_id,
        run_token=run_token,
        attempt_id=attempt_id,
        bundle_id=bundle_id,
        task_ref=task_ref,
        architecture=architecture,
        epochs=epochs,
        artifact_root=artifact_root,
        local_bundle_path=local_bundle_path,
        local_result_path=local_result_path,
        submission_id=submission_id,
        execution=execution,
        state="submitting",
        ray_status="",
        message="",
        created_at=now,
        updated_at=now,
    )


def write_external_run_record(
    path: str | Path, record: ExternalTrainingRunRecord
) -> Path:
    destination = Path(path).resolve(strict=False)
    parent = destination.parent.resolve(strict=True)
    temporary = parent / f".{destination.name}.tmp-{uuid4().hex}"
    temporary.write_bytes(canonical_json_bytes(record.to_document()))
    os.replace(temporary, destination)
    return destination.resolve(strict=True)


def read_external_run_record(path: str | Path) -> ExternalTrainingRunRecord:
    document = parse_canonical_json_bytes(
        Path(path).resolve(strict=True).read_bytes(),
        max_bytes=MAX_EXTERNAL_RUN_RECORD_BYTES,
    )
    if not isinstance(document, Mapping):
        raise ValueError("External run record must be an object")
    return ExternalTrainingRunRecord.from_document(document)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _required_int(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"External run record {field_name} must be int")
    return value


def _required_str(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"External run record {field_name} must be str")
    return value


__all__ = [
    "EXTERNAL_RUN_RECORD_FORMAT",
    "ExternalTrainingRunRecord",
    "new_external_run_record",
    "read_external_run_record",
    "write_external_run_record",
]
