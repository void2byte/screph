"""Publish and reload the immutable result of an image-training run."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Mapping

from project_core import ArtifactReader, ArtifactStore, validate_sha256_digest
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.model_checkpoint_contract import CANDIDATE_FORMAT
from training_experiments.model_catalog import training_model_definition
from training_experiments.training_inputs import load_verified_training_experiment
from training_experiments.training_output_verification import (
    TrainingOutputVerificationError,
    load_training_output_verification,
    require_candidate_output_verification,
)

TRAINING_RUN_OUTPUT_FORMAT = "screph.image-training-run-output.v2"
_SUPPORTED_TASKS = {
    "classification.single_label.v1": "classification",
    "detection.axis_aligned_boxes.v1": "detection",
    "segmentation.instance_masks.v1": "segmentation",
}


@dataclass(frozen=True, slots=True)
class TrainingRunResult:
    run_id: str
    experiment_spec_ref: str
    experiment_spec_digest: str
    dataset_version_ref: str
    dataset_version_digest: str
    parent_dataset_version_ref: str | None
    dataset_version_diff_ref: str | None
    dataset_version_diff_digest: str | None
    version_diff_summary: tuple[tuple[str, int], ...]
    checkpoint_ref: str
    checkpoint_digest: str
    metrics_ref: str
    metrics_digest: str
    candidate_manifest_ref: str
    candidate_manifest_digest: str
    metrics: tuple[tuple[str, object], ...]
    execution: tuple[tuple[str, object], ...]


@dataclass(frozen=True, slots=True)
class TrainingResultPublicationRequest:
    artifact_root: str
    work_dir: str
    run_token: str
    run_id: str
    task_ref: str
    draft_id: str
    draft_revision: int
    experiment_spec_ref: str
    experiment_spec_digest: str
    base_model_ref: str
    base_model_digest: str
    architecture: str
    backend_ref: str
    pretrained: bool
    epochs: int
    batch_size: int
    learning_rate: float
    image_size: int
    validation_fraction: float
    test_fraction: float
    seed: int
    augmentation: bool
    requested_device: str
    dataset_version_ref: str
    dataset_version_digest: str
    parent_dataset_version_ref: str | None
    dataset_version_diff_ref: str | None
    dataset_version_diff_digest: str | None
    version_diff_summary: tuple[tuple[str, int], ...]
    class_ids: tuple[str, ...]
    class_names: tuple[str, ...]
    execution: TrainingExecutionEvidence

    def __post_init__(self) -> None:
        if self.task_ref not in _SUPPORTED_TASKS:
            raise ValueError(f"Unsupported image-training task: {self.task_ref}")
        if (
            training_model_definition(self.task_ref, self.architecture).backend_ref
            != self.backend_ref
        ):
            raise ValueError("Training backend does not match the selected model")
        if type(self.draft_id) is not str or not self.draft_id.strip():
            raise ValueError("draft_id must be a non-empty string")
        if (
            isinstance(self.draft_revision, bool)
            or not isinstance(self.draft_revision, int)
            or self.draft_revision < 1
        ):
            raise ValueError("draft_revision must be positive")
        if type(self.validation_fraction) not in {int, float}:
            raise TypeError("validation_fraction must be numeric")
        if type(self.test_fraction) not in {int, float}:
            raise TypeError("test_fraction must be numeric")
        if not 0.0 <= float(self.validation_fraction) <= 0.5:
            raise ValueError("validation_fraction must be in 0..0.5")
        if not 0.0 <= float(self.test_fraction) <= 0.5:
            raise ValueError("test_fraction must be in 0..0.5")
        if float(self.validation_fraction) + float(self.test_fraction) > 0.5:
            raise ValueError("validation_fraction + test_fraction must not exceed 0.5")
        if not self.run_token or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
            for character in self.run_token
        ):
            raise ValueError("run_token must be a portable artifact segment")
        if len(self.class_ids) != len(self.class_names) or not self.class_ids:
            raise ValueError("class_ids and class_names must be non-empty and aligned")
        for digest in (
            self.experiment_spec_digest,
            self.base_model_digest,
            self.dataset_version_digest,
        ):
            validate_sha256_digest(digest)
        for digest in (self.dataset_version_diff_digest,):
            if digest is not None:
                validate_sha256_digest(digest)
        if (self.dataset_version_diff_ref is None) != (
            self.dataset_version_diff_digest is None
        ):
            raise ValueError("dataset version diff ref and digest must be paired")
        if self.execution.per_worker_batch_size != self.batch_size:
            raise ValueError("Execution evidence batch size differs from recipe")


def training_result_publication_request_to_document(
    request: TrainingResultPublicationRequest,
) -> dict[str, object]:
    if not isinstance(request, TrainingResultPublicationRequest):
        raise TypeError("request must be TrainingResultPublicationRequest")
    return {
        "artifact_root": request.artifact_root,
        "work_dir": request.work_dir,
        "run_token": request.run_token,
        "run_id": request.run_id,
        "task_ref": request.task_ref,
        "draft_id": request.draft_id,
        "draft_revision": request.draft_revision,
        "experiment_spec_ref": request.experiment_spec_ref,
        "experiment_spec_digest": request.experiment_spec_digest,
        "base_model_ref": request.base_model_ref,
        "base_model_digest": request.base_model_digest,
        "architecture": request.architecture,
        "backend_ref": request.backend_ref,
        "pretrained": request.pretrained,
        "epochs": request.epochs,
        "batch_size": request.batch_size,
        "learning_rate": request.learning_rate,
        "image_size": request.image_size,
        "validation_fraction": request.validation_fraction,
        "test_fraction": request.test_fraction,
        "seed": request.seed,
        "augmentation": request.augmentation,
        "requested_device": request.requested_device,
        "dataset_version_ref": request.dataset_version_ref,
        "dataset_version_digest": request.dataset_version_digest,
        "parent_dataset_version_ref": request.parent_dataset_version_ref,
        "dataset_version_diff_ref": request.dataset_version_diff_ref,
        "dataset_version_diff_digest": request.dataset_version_diff_digest,
        "version_diff_summary": dict(request.version_diff_summary),
        "class_ids": list(request.class_ids),
        "class_names": list(request.class_names),
        "execution": request.execution.to_document(),
    }


def training_result_publication_request_from_document(
    document: object,
) -> TrainingResultPublicationRequest:
    if not isinstance(document, Mapping):
        raise ValueError("Training publication request must be an object")
    expected = {
        "artifact_root",
        "work_dir",
        "run_token",
        "run_id",
        "task_ref",
        "draft_id",
        "draft_revision",
        "experiment_spec_ref",
        "experiment_spec_digest",
        "base_model_ref",
        "base_model_digest",
        "architecture",
        "backend_ref",
        "pretrained",
        "epochs",
        "batch_size",
        "learning_rate",
        "image_size",
        "validation_fraction",
        "test_fraction",
        "seed",
        "augmentation",
        "requested_device",
        "dataset_version_ref",
        "dataset_version_digest",
        "parent_dataset_version_ref",
        "dataset_version_diff_ref",
        "dataset_version_diff_digest",
        "version_diff_summary",
        "class_ids",
        "class_names",
        "execution",
    }
    if set(document) != expected:
        raise ValueError("Training publication request fields differ")
    summary = document["version_diff_summary"]
    class_ids = document["class_ids"]
    class_names = document["class_names"]
    if (
        not isinstance(summary, Mapping)
        or not isinstance(class_ids, list)
        or not isinstance(class_names, list)
    ):
        raise ValueError("Training publication collections are invalid")

    def text(field: str) -> str:
        value = document[field]
        if type(value) is not str or not value:
            raise ValueError(f"Training publication is missing {field}")
        return value

    def optional_text(field: str) -> str | None:
        value = document[field]
        if value is None:
            return None
        if type(value) is not str or not value:
            raise ValueError(f"Training publication has invalid {field}")
        return value

    def boolean(field: str) -> bool:
        value = document[field]
        if type(value) is not bool:
            raise ValueError(f"Training publication has invalid {field}")
        return value

    def integer(field: str) -> int:
        value = document[field]
        if type(value) is not int:
            raise ValueError(f"Training publication has invalid {field}")
        return value

    def number(field: str) -> float:
        value = document[field]
        if type(value) not in {int, float}:
            raise ValueError(f"Training publication has invalid {field}")
        return float(value)

    return TrainingResultPublicationRequest(
        artifact_root=text("artifact_root"),
        work_dir=text("work_dir"),
        run_token=text("run_token"),
        run_id=text("run_id"),
        task_ref=text("task_ref"),
        draft_id=text("draft_id"),
        draft_revision=integer("draft_revision"),
        experiment_spec_ref=text("experiment_spec_ref"),
        experiment_spec_digest=text("experiment_spec_digest"),
        base_model_ref=text("base_model_ref"),
        base_model_digest=text("base_model_digest"),
        architecture=text("architecture"),
        backend_ref=text("backend_ref"),
        pretrained=boolean("pretrained"),
        epochs=int(document["epochs"]),
        batch_size=int(document["batch_size"]),
        learning_rate=float(document["learning_rate"]),
        image_size=int(document["image_size"]),
        validation_fraction=number("validation_fraction"),
        test_fraction=number("test_fraction"),
        seed=int(document["seed"]),
        augmentation=boolean("augmentation"),
        requested_device=text("requested_device"),
        dataset_version_ref=text("dataset_version_ref"),
        dataset_version_digest=text("dataset_version_digest"),
        parent_dataset_version_ref=optional_text("parent_dataset_version_ref"),
        dataset_version_diff_ref=optional_text("dataset_version_diff_ref"),
        dataset_version_diff_digest=optional_text("dataset_version_diff_digest"),
        version_diff_summary=tuple(
            sorted((str(key), int(value)) for key, value in summary.items())
        ),
        class_ids=tuple(str(value) for value in class_ids),
        class_names=tuple(str(value) for value in class_names),
        execution=TrainingExecutionEvidence.from_document(document["execution"]),
    )


@dataclass(frozen=True, slots=True)
class PublishedTrainingResult:
    result: TrainingRunResult
    output_manifest_ref: str
    output_manifest_digest: str


def publish_training_result(
    request: TrainingResultPublicationRequest,
) -> PublishedTrainingResult:
    """Copy worker outputs to ArtifactStore and publish the terminal manifest."""

    if not isinstance(request, TrainingResultPublicationRequest):
        raise TypeError("request must be TrainingResultPublicationRequest")
    work_dir = Path(request.work_dir).resolve(strict=True)
    checkpoint_path = (work_dir / "best-model.pt").resolve(strict=True)
    metrics_path = (work_dir / "metrics.json").resolve(strict=True)
    if checkpoint_path.parent != work_dir or metrics_path.parent != work_dir:
        raise RuntimeError("Training worker output escaped its run directory")

    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))
    experiment_payload = load_verified_training_experiment(
        artifacts, request.experiment_spec_ref, request.experiment_spec_digest,
        expected_task_ref=request.task_ref,
    )
    if (experiment_payload["dataset_version_ref"] != request.dataset_version_ref
            or experiment_payload["dataset_version_digest"] != request.dataset_version_digest):
        raise RuntimeError("Publication DatasetVersion does not match its ExperimentSpec")
    for artifact_ref, expected_digest, label in (
        (
            request.experiment_spec_ref,
            request.experiment_spec_digest,
            "ExperimentSpec",
        ),
        (request.base_model_ref, request.base_model_digest, "base model"),
        (
            request.dataset_version_ref,
            request.dataset_version_digest,
            "DatasetVersion",
        ),
    ):
        _require_artifact_digest(
            artifacts,
            artifact_ref=artifact_ref,
            expected_digest=expected_digest,
            label=label,
        )
    task_token = _SUPPORTED_TASKS[request.task_ref]
    experiment_backend = (
        experiment_payload.get("backend")
        if isinstance(experiment_payload, dict)
        else None
    )
    if (
        not isinstance(experiment_backend, Mapping)
        or experiment_backend.get("backend_ref") != request.backend_ref
        or type(experiment_backend.get("backend_version")) is not str
        or not experiment_backend.get("backend_version")
    ):
        raise RuntimeError("Experiment training backend differs from publication")
    backend_version = str(experiment_backend["backend_version"])
    if (
        experiment_payload.get("task_ref") != request.task_ref
        or experiment_payload.get("run_id") != request.run_id
        or not isinstance(experiment_payload.get("recipe"), Mapping)
        or experiment_payload["recipe"].get("image_size_px") != request.image_size
    ):
        raise RuntimeError("Experiment identity differs from publication")
    training_sample_count, validation_sample_count = _training_split_counts(
        artifacts,
        experiment_payload,
    )
    try:
        output_verification = load_training_output_verification(
            work_dir=work_dir,
            task_ref=request.task_ref,
            backend_ref=request.backend_ref,
            backend_version=backend_version,
            architecture=request.architecture,
            class_ids=request.class_ids,
            class_names=request.class_names,
            image_size=request.image_size,
            experiment_spec_ref=request.experiment_spec_ref,
            experiment_spec_digest=request.experiment_spec_digest,
            training_sample_count=training_sample_count,
            validation_sample_count=validation_sample_count,
        )
    except TrainingOutputVerificationError as error:
        raise RuntimeError(str(error)) from error
    producer = f"learning.{task_token}_training"
    prefix = f"experiments/runs/{request.run_token}"
    checkpoint = artifacts.write_file(
        f"{prefix}/best-model.pt",
        checkpoint_path,
        expected_source_digest=str(output_verification["checkpoint_sha256"]),
        media_type="application/octet-stream",
        file_ext="pt",
        producer=producer,
    )
    metrics = artifacts.write_file(
        f"{prefix}/metrics.json",
        metrics_path,
        expected_source_digest=str(output_verification["metrics_sha256"]),
        media_type="application/json",
        file_ext="json",
        producer=producer,
    )
    metrics_payload = artifacts.load_json(metrics.artifact_ref)
    if not isinstance(metrics_payload, dict):
        raise RuntimeError("Worker metrics must be an object")
    created_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    candidate_payload = {
        "format": CANDIDATE_FORMAT,
        "run_id": request.run_id,
        "task_ref": request.task_ref,
        "experiment_spec_ref": request.experiment_spec_ref,
        "experiment_spec_digest": request.experiment_spec_digest,
        "base_model_ref": request.base_model_ref,
        "base_model_digest": request.base_model_digest,
        "architecture": request.architecture,
        "backend_ref": request.backend_ref,
        "backend_version": backend_version,
        "pretrained": request.pretrained,
        "recipe": {
            "draft_id": request.draft_id,
            "draft_revision": request.draft_revision,
            "epochs": request.epochs,
            "batch_size": request.batch_size,
            "learning_rate": request.learning_rate,
            "image_size": request.image_size,
            "validation_fraction": request.validation_fraction,
            "test_fraction": request.test_fraction,
            "seed": request.seed,
            "augmentation": request.augmentation,
            "requested_device": request.requested_device,
        },
        "execution": request.execution.to_document(),
        "dataset_version_ref": request.dataset_version_ref,
        "dataset_version_digest": request.dataset_version_digest,
        "parent_dataset_version_ref": request.parent_dataset_version_ref,
        "dataset_version_diff_ref": request.dataset_version_diff_ref,
        "dataset_version_diff_digest": request.dataset_version_diff_digest,
        "version_diff_summary": dict(request.version_diff_summary),
        "checkpoint_ref": checkpoint.artifact_ref,
        "checkpoint_digest": checkpoint.content_sha256,
        "metrics_ref": metrics.artifact_ref,
        "metrics_digest": metrics.content_sha256,
        "output_verification": output_verification,
        "class_ids": list(request.class_ids),
        "class_names": list(request.class_names),
        "created_at": created_at,
    }
    try:
        require_candidate_output_verification(artifacts, candidate_payload)
    except TrainingOutputVerificationError as error:
        raise RuntimeError(str(error)) from error
    candidate_manifest = artifacts.write_json(
        f"{prefix}/candidate-model.json", candidate_payload, producer=producer,
    )
    for record, label in (
        (checkpoint, "training checkpoint"),
        (metrics, "training metrics"),
        (candidate_manifest, "candidate manifest"),
    ):
        _require_artifact_digest(
            artifacts,
            artifact_ref=record.artifact_ref,
            expected_digest=record.content_sha256,
            label=label,
        )
    output_payload = {
        "format": TRAINING_RUN_OUTPUT_FORMAT,
        "run_id": request.run_id,
        "experiment_spec_ref": request.experiment_spec_ref,
        "experiment_spec_digest": request.experiment_spec_digest,
        "dataset_version_ref": request.dataset_version_ref,
        "dataset_version_digest": request.dataset_version_digest,
        "parent_dataset_version_ref": request.parent_dataset_version_ref,
        "dataset_version_diff_ref": request.dataset_version_diff_ref,
        "dataset_version_diff_digest": request.dataset_version_diff_digest,
        "version_diff_summary": dict(request.version_diff_summary),
        "checkpoint_ref": checkpoint.artifact_ref,
        "checkpoint_digest": checkpoint.content_sha256,
        "metrics_ref": metrics.artifact_ref,
        "metrics_digest": metrics.content_sha256,
        "candidate_manifest_ref": candidate_manifest.artifact_ref,
        "candidate_manifest_digest": candidate_manifest.content_sha256,
        "metrics": metrics_payload,
        "execution": request.execution.to_document(),
        "created_at": created_at,
    }
    output_manifest = artifacts.write_json(
        f"{prefix}/run-output.json",
        output_payload,
        producer="training_experiments.result_publication",
    )
    _require_artifact_digest(
        artifacts,
        artifact_ref=output_manifest.artifact_ref,
        expected_digest=output_manifest.content_sha256,
        label="training output manifest",
    )
    return PublishedTrainingResult(
        result=_result_from_payload(output_payload),
        output_manifest_ref=output_manifest.artifact_ref,
        output_manifest_digest=output_manifest.content_sha256,
    )


def load_training_run_result(
    *,
    artifact_root: str | Path,
    output_manifest_ref: str,
    output_manifest_digest: str,
) -> TrainingRunResult:
    """Reload a completed run using the exact manifest named by run control."""

    expected_digest = validate_sha256_digest(output_manifest_digest)
    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    if artifacts.current_digest(output_manifest_ref) != expected_digest:
        raise RuntimeError("Training output manifest digest changed")
    payload = artifacts.load_json(output_manifest_ref)
    if not isinstance(payload, Mapping):
        raise RuntimeError("Training output manifest must be an object")
    result = _result_from_payload(payload)
    for artifact_ref, expected_digest, label in (
        (result.checkpoint_ref, result.checkpoint_digest, "training checkpoint"),
        (result.metrics_ref, result.metrics_digest, "training metrics"),
        (
            result.candidate_manifest_ref,
            result.candidate_manifest_digest,
            "candidate manifest",
        ),
    ):
        _require_artifact_digest(
            artifacts,
            artifact_ref=artifact_ref,
            expected_digest=expected_digest,
            label=label,
        )
    metrics_payload = artifacts.load_json(result.metrics_ref)
    if not isinstance(metrics_payload, Mapping) or dict(metrics_payload) != dict(
        result.metrics
    ):
        raise RuntimeError("Training metrics disagree with the output manifest")
    candidate = artifacts.load_json(result.candidate_manifest_ref)
    if not isinstance(candidate, Mapping):
        raise RuntimeError("Training candidate manifest must be an object")
    try:
        require_candidate_output_verification(artifacts, candidate)
    except TrainingOutputVerificationError as error:
        raise RuntimeError(str(error)) from error
    return result


def _training_split_counts(
    artifacts: ArtifactStore,
    experiment: Mapping[str, object],
) -> tuple[int, int]:
    training_view = experiment.get("training_data_view")
    if not isinstance(training_view, Mapping):
        raise RuntimeError("Experiment training data view is missing")
    artifact_ref = str(training_view.get("materialization_ref") or "")
    expected_digest = str(training_view.get("materialization_digest") or "")
    _require_artifact_digest(
        artifacts,
        artifact_ref=artifact_ref,
        expected_digest=expected_digest,
        label="training data view",
    )
    counts = {"train": 0, "validation": 0}
    with artifacts.resolve_ref(artifact_ref).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise RuntimeError(
                    f"Training data view row {line_number} is invalid"
                ) from error
            if not isinstance(row, Mapping) or row.get("split") not in counts:
                raise RuntimeError(
                    f"Training data view row {line_number} has an invalid split"
                )
            counts[str(row["split"])] += 1
    if counts["train"] < 1 or counts["validation"] < 1:
        raise RuntimeError("Training data view must contain train and validation rows")
    return counts["train"], counts["validation"]


def _result_from_payload(payload: Mapping[str, object]) -> TrainingRunResult:
    if payload.get("format") != TRAINING_RUN_OUTPUT_FORMAT:
        raise RuntimeError("Training output manifest has an unsupported format")
    metrics = payload.get("metrics")
    summary = payload.get("version_diff_summary")
    if not isinstance(metrics, Mapping) or not isinstance(summary, Mapping):
        raise RuntimeError("Training output manifest is incomplete")
    execution = TrainingExecutionEvidence.from_document(payload.get("execution"))

    def required_text(field: str) -> str:
        value = payload.get(field)
        if type(value) is not str or not value:
            raise RuntimeError(f"Training output manifest is missing {field}")
        return value

    for field in (
        "experiment_spec_digest",
        "dataset_version_digest",
        "checkpoint_digest",
        "metrics_digest",
        "candidate_manifest_digest",
    ):
        validate_sha256_digest(required_text(field))
    diff_digest_value = payload.get("dataset_version_diff_digest")
    if diff_digest_value is not None:
        validate_sha256_digest(str(diff_digest_value))
    try:
        summary_items = tuple(
            sorted((str(key), int(value)) for key, value in summary.items())
        )
    except (TypeError, ValueError) as error:
        raise RuntimeError(
            "Training output manifest has an invalid diff summary"
        ) from error
    return TrainingRunResult(
        run_id=required_text("run_id"),
        experiment_spec_ref=required_text("experiment_spec_ref"),
        experiment_spec_digest=required_text("experiment_spec_digest"),
        dataset_version_ref=required_text("dataset_version_ref"),
        dataset_version_digest=required_text("dataset_version_digest"),
        parent_dataset_version_ref=_optional_text(
            payload.get("parent_dataset_version_ref")
        ),
        dataset_version_diff_ref=_optional_text(
            payload.get("dataset_version_diff_ref")
        ),
        dataset_version_diff_digest=_optional_text(diff_digest_value),
        version_diff_summary=summary_items,
        checkpoint_ref=required_text("checkpoint_ref"),
        checkpoint_digest=required_text("checkpoint_digest"),
        metrics_ref=required_text("metrics_ref"),
        metrics_digest=required_text("metrics_digest"),
        candidate_manifest_ref=required_text("candidate_manifest_ref"),
        candidate_manifest_digest=required_text("candidate_manifest_digest"),
        metrics=tuple(sorted((str(key), value) for key, value in metrics.items())),
        execution=tuple(sorted(execution.to_document().items())),
    )


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if type(value) is not str or not value:
        raise RuntimeError("Training output manifest has an invalid optional reference")
    return value


def _require_artifact_digest(
    artifacts: ArtifactReader,
    *,
    artifact_ref: str,
    expected_digest: str,
    label: str,
) -> None:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise RuntimeError(f"{label} digest changed")


__all__ = [
    "PublishedTrainingResult",
    "TRAINING_RUN_OUTPUT_FORMAT",
    "TrainingResultPublicationRequest",
    "TrainingRunResult",
    "load_training_run_result",
    "publish_training_result",
    "training_result_publication_request_from_document",
    "training_result_publication_request_to_document",
]
