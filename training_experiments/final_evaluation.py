"""Immutable contracts for a candidate's explicit locked-test evaluation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import json
import math
from pathlib import Path
from uuid import uuid4

from project_core import ArtifactStore, sha256_bytes
from project_core.serialization import MAX_CANONICAL_JSON_BYTES
from learning_data.dataset_version import load_verified_dataset_version

from .candidate_runtime import (
    CANDIDATE_FORMAT,
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    SEGMENTATION_TASK_REF,
)
from .training_inputs import TrainingInputError, load_verified_training_experiment
from .metric_refs import metric_name_for_ref


FINAL_EVALUATION_SPEC_FORMAT = "screph.image-final-evaluation-spec.v1"
FINAL_EVALUATION_RESULT_FORMAT = "screph.image-final-evaluation-result.v1"
FINAL_EVALUATION_METRICS_FORMAT = "screph.image-final-evaluation-metrics.v1"
FINAL_EVALUATION_ERRORS_FORMAT = "screph.image-final-evaluation-errors.v1"
LOCKED_TEST_EXPOSURE_FORMAT = "screph.locked-test-exposure.v1"

_TEST_VIEW_TRANSFORMS = {
    CLASSIFICATION_TASK_REF: "transform:classification-locked-test-view-v1",
    DETECTION_TASK_REF: "transform:detection-locked-test-view-v1",
    SEGMENTATION_TASK_REF: "transform:segmentation-locked-test-view-v1",
}

_EVALUATION_IDENTITY_FIELDS = (
    "evaluation_id",
    "source_run_id",
    "task_ref",
    "candidate_manifest_ref",
    "candidate_manifest_digest",
    "dataset_version_ref",
    "dataset_version_digest",
    "test_view_ref",
    "test_view_digest",
    "test_sample_count",
)


class FinalEvaluationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class FinalEvaluationRequest:
    artifact_root: str
    source_run_id: str
    candidate_manifest_ref: str
    candidate_manifest_digest: str
    device: str
    actor_ref: str = "actor:human:local"

    def __post_init__(self) -> None:
        if not self.source_run_id:
            raise ValueError("source_run_id is required")
        if self.device not in {"auto", "cpu", "cuda"}:
            raise ValueError("device must be auto, cpu, or cuda")
        if not self.actor_ref:
            raise ValueError("actor_ref is required")


@dataclass(frozen=True, slots=True)
class FrozenFinalEvaluation:
    evaluation_id: str
    evaluation_token: str
    spec_ref: str
    spec_digest: str
    source_run_id: str
    task_ref: str
    candidate_manifest_ref: str
    candidate_manifest_digest: str
    dataset_version_ref: str
    dataset_version_digest: str
    test_view_ref: str
    test_view_digest: str
    test_sample_count: int
    exposure_ref: str
    exposure_digest: str


@dataclass(frozen=True, slots=True)
class FinalEvaluationResult:
    evaluation_id: str
    source_run_id: str
    task_ref: str
    candidate_manifest_ref: str
    candidate_manifest_digest: str
    dataset_version_ref: str
    dataset_version_digest: str
    test_sample_count: int
    metric_protocol_ref: str
    metric_protocol_version: str
    primary_metric_ref: str
    metrics_ref: str
    metrics_digest: str
    error_index_ref: str
    error_index_digest: str
    result_ref: str
    result_digest: str
    metrics: tuple[tuple[str, object], ...]
    errors: tuple[dict[str, object], ...]
    device: str
    created_at: str


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _verified_mapping(
    artifacts: ArtifactStore,
    artifact_ref: str,
    expected_digest: str,
    label: str,
) -> dict[str, object]:
    encoded = artifacts.read_bytes(artifact_ref, max_bytes=MAX_CANONICAL_JSON_BYTES)
    if sha256_bytes(encoded) != expected_digest:
        raise FinalEvaluationError(f"{label} digest changed")
    payload = json.loads(encoded)
    if not isinstance(payload, dict):
        raise FinalEvaluationError(f"{label} must be an object")
    return payload


def _read_test_rows(
    artifacts: ArtifactStore,
    *,
    artifact_ref: str,
    expected_digest: str,
) -> tuple[dict[str, object], ...]:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise FinalEvaluationError("Locked test view digest changed")
    rows: list[dict[str, object]] = []
    with artifacts.resolve_ref(artifact_ref).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("split") != "test":
                raise FinalEvaluationError(
                    f"Locked test row {line_number} is invalid"
                )
            rows.append(row)
    sample_ids = tuple(str(row.get("sample_id") or "") for row in rows)
    if not rows or any(not sample_id for sample_id in sample_ids):
        raise FinalEvaluationError("Locked test view is empty or incomplete")
    if len(sample_ids) != len(set(sample_ids)):
        raise FinalEvaluationError("Locked test sample IDs are duplicated")
    for row in rows:
        media_ref = str(row.get("artifact_ref") or "")
        media_digest = str(row.get("content_sha256") or "")
        if artifacts.current_digest(media_ref) != media_digest:
            raise FinalEvaluationError(
                f"Locked test media digest changed: {row['sample_id']}"
            )
    return tuple(rows)


def prepare_final_evaluation(
    request: FinalEvaluationRequest,
) -> FrozenFinalEvaluation:
    """Publish an explicit exposure receipt and immutable EvaluationRun spec."""

    if not isinstance(request, FinalEvaluationRequest):
        raise TypeError("request must be FinalEvaluationRequest")
    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))
    candidate = _verified_mapping(
        artifacts,
        request.candidate_manifest_ref,
        request.candidate_manifest_digest,
        "Candidate manifest",
    )
    if candidate.get("format") != CANDIDATE_FORMAT:
        raise FinalEvaluationError("Candidate manifest format is unsupported")
    if candidate.get("run_id") != request.source_run_id:
        raise FinalEvaluationError("Candidate does not belong to the selected run")
    task_ref = str(candidate.get("task_ref") or "")
    if task_ref not in _TEST_VIEW_TRANSFORMS:
        raise FinalEvaluationError("Candidate task is unsupported")
    for ref_field, digest_field, label in (
        ("checkpoint_ref", "checkpoint_digest", "Candidate checkpoint"),
        ("experiment_spec_ref", "experiment_spec_digest", "ExperimentSpec"),
        ("dataset_version_ref", "dataset_version_digest", "DatasetVersion"),
    ):
        artifact_ref = str(candidate.get(ref_field) or "")
        digest = str(candidate.get(digest_field) or "")
        if artifacts.current_digest(artifact_ref) != digest:
            raise FinalEvaluationError(f"{label} digest changed")

    experiment_ref = str(candidate["experiment_spec_ref"])
    experiment_digest = str(candidate["experiment_spec_digest"])
    try:
        experiment = load_verified_training_experiment(
            artifacts, experiment_ref, experiment_digest, expected_task_ref=task_ref,
        )
    except TrainingInputError as error:
        raise FinalEvaluationError(str(error)) from error
    if (
        experiment.get("run_id") != request.source_run_id
        or experiment.get("task_ref") != task_ref
        or experiment.get("dataset_version_ref")
        != candidate.get("dataset_version_ref")
        or experiment.get("dataset_version_digest")
        != candidate.get("dataset_version_digest")
    ):
        raise FinalEvaluationError("ExperimentSpec does not match the candidate")

    dataset_ref = str(candidate["dataset_version_ref"])
    dataset_digest = str(candidate["dataset_version_digest"])
    try:
        dataset = load_verified_dataset_version(
            artifacts, dataset_ref, dataset_digest, expected_task_ref=task_ref,
        )
    except (RuntimeError, ValueError) as error:
        raise FinalEvaluationError(str(error)) from error
    if dataset.get("test_policy") != "locked":
        raise FinalEvaluationError(
            "This DatasetVersion has no locked test; the candidate remains a train/validation prototype"
        )
    transform_ref = _TEST_VIEW_TRANSFORMS[task_ref]
    test_transform = next(
        (
            item
            for item in dataset["materialized_transforms"]
            if item.get("transform_ref") == transform_ref
        ),
        None,
    )
    if not isinstance(test_transform, Mapping):
        raise FinalEvaluationError("DatasetVersion has no locked test materialization")
    test_view_ref = str(test_transform.get("artifact_ref") or "")
    test_view_digest = str(test_transform.get("content_sha256") or "")
    test_rows = _read_test_rows(
        artifacts,
        artifact_ref=test_view_ref,
        expected_digest=test_view_digest,
    )
    split_ref = str(dataset["split_ref"])
    split_digest = str(dataset["split_digest"])
    if artifacts.current_digest(split_ref) != split_digest:
        raise FinalEvaluationError("Split assignment digest changed")

    class_ids = candidate.get("class_ids")
    class_names = candidate.get("class_names")
    recipe = candidate.get("recipe")
    evaluator = experiment.get("evaluator")
    if (
        not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or not class_ids
        or len(class_ids) != len(class_names)
        or not isinstance(recipe, Mapping)
        or not isinstance(evaluator, Mapping)
    ):
        raise FinalEvaluationError("Candidate evaluation identity is incomplete")

    evaluation_token = uuid4().hex
    evaluation_id = f"evaluation:{evaluation_token}"
    prefix = f"evaluations/runs/{evaluation_token}"
    created_at = _utc_now()
    exposure = artifacts.write_json(
        f"{prefix}/test-exposure.json",
        {
            "format": LOCKED_TEST_EXPOSURE_FORMAT,
            "evaluation_id": evaluation_id,
            "purpose": "final_test",
            "source_run_id": request.source_run_id,
            "candidate_manifest_ref": request.candidate_manifest_ref,
            "candidate_manifest_digest": request.candidate_manifest_digest,
            "dataset_version_ref": dataset_ref,
            "dataset_version_digest": dataset_digest,
            "split_assignment_ref": split_ref,
            "split_assignment_digest": split_digest,
            "test_view_ref": test_view_ref,
            "test_view_digest": test_view_digest,
            "test_sample_count": len(test_rows),
            "actor_ref": request.actor_ref,
            "created_at": created_at,
        },
        producer="training_experiments.final_evaluation",
    )
    spec = artifacts.write_json(
        f"{prefix}/evaluation-spec.json",
        {
            "format": FINAL_EVALUATION_SPEC_FORMAT,
            "evaluation_id": evaluation_id,
            "purpose": "final_test",
            "source_run_id": request.source_run_id,
            "task_ref": task_ref,
            "candidate_manifest_ref": request.candidate_manifest_ref,
            "candidate_manifest_digest": request.candidate_manifest_digest,
            "experiment_spec_ref": experiment_ref,
            "experiment_spec_digest": experiment_digest,
            "dataset_version_ref": dataset_ref,
            "dataset_version_digest": dataset_digest,
            "split_assignment_ref": split_ref,
            "split_assignment_digest": split_digest,
            "test_view_ref": test_view_ref,
            "test_view_digest": test_view_digest,
            "test_sample_count": len(test_rows),
            "class_ids": list(class_ids),
            "class_names": list(class_names),
            "architecture": str(candidate.get("architecture") or ""),
            "image_size": int(recipe.get("image_size") or 0),
            "metric_protocol_ref": str(evaluator.get("metric_protocol_ref") or ""),
            "metric_protocol_version": str(
                evaluator.get("metric_protocol_version") or ""
            ),
            "primary_metric_ref": str(evaluator.get("primary_metric_ref") or ""),
            "primary_metric_direction": str(
                evaluator.get("primary_metric_direction") or ""
            ),
            "device": request.device,
            "exposure_ref": exposure.artifact_ref,
            "exposure_digest": exposure.content_sha256,
            "created_by_actor_ref": request.actor_ref,
            "created_at": created_at,
        },
        producer="training_experiments.final_evaluation",
    )
    return FrozenFinalEvaluation(
        evaluation_id=evaluation_id,
        evaluation_token=evaluation_token,
        spec_ref=spec.artifact_ref,
        spec_digest=spec.content_sha256,
        source_run_id=request.source_run_id,
        task_ref=task_ref,
        candidate_manifest_ref=request.candidate_manifest_ref,
        candidate_manifest_digest=request.candidate_manifest_digest,
        dataset_version_ref=dataset_ref,
        dataset_version_digest=dataset_digest,
        test_view_ref=test_view_ref,
        test_view_digest=test_view_digest,
        test_sample_count=len(test_rows),
        exposure_ref=exposure.artifact_ref,
        exposure_digest=exposure.content_sha256,
    )


def _require_matching_evaluation_spec(
    spec: Mapping[str, object], identity: Mapping[str, object], device: object
) -> None:
    if (
        spec.get("format") != FINAL_EVALUATION_SPEC_FORMAT
        or spec.get("purpose") != "final_test"
        or type(spec.get("test_sample_count")) is not int
        or spec["test_sample_count"] <= 0
        or any(
            type(spec.get(field)) is not str or not spec[field]
            for field in _EVALUATION_IDENTITY_FIELDS
            if field != "test_sample_count"
        )
        or any(
            type(spec.get(field)) is not str or not spec[field]
            for field in (
                "metric_protocol_ref",
                "metric_protocol_version",
                "primary_metric_ref",
            )
        )
        or any(
            spec.get(field) != identity.get(field)
            for field in _EVALUATION_IDENTITY_FIELDS
        )
        or spec.get("device") not in ("auto", "cpu", "cuda")
        or device not in ("cpu", "cuda")
        or (spec["device"] != "auto" and spec["device"] != device)
    ):
        raise FinalEvaluationError("EvaluationRun result does not match its frozen spec")


def _validate_final_metrics(metrics: Mapping[str, object], primary_metric_ref: str) -> None:
    try:
        primary_name = metric_name_for_ref(primary_metric_ref)
    except ValueError as error:
        raise FinalEvaluationError("Final evaluation primary metric is invalid") from error
    primary_value = metrics.get(primary_name)
    if type(primary_value) not in (int, float) or not 0.0 <= primary_value <= 1.0:
        raise FinalEvaluationError(
            f"Final metric {primary_name} must be a finite number in 0..1"
        )
    for name, value in metrics.items():
        if type(value) in (int, float) and not math.isfinite(float(value)):
            raise FinalEvaluationError(f"Final metric {name} is not finite")


def publish_final_evaluation_result(
    frozen: FrozenFinalEvaluation,
    worker_result: Mapping[str, object],
    *,
    artifact_root: str | Path,
) -> FinalEvaluationResult:
    """Publish metrics, error index, and the terminal EvaluationRun manifest."""

    if not isinstance(frozen, FrozenFinalEvaluation):
        raise TypeError("frozen must be FrozenFinalEvaluation")
    if not isinstance(worker_result, Mapping):
        raise TypeError("worker_result must be a mapping")
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    spec = _verified_mapping(
        artifacts,
        frozen.spec_ref,
        frozen.spec_digest,
        "EvaluationRun spec",
    )
    if (
        worker_result.get("format")
        != "screph.image-final-evaluation-worker-result.v1"
        or worker_result.get("evaluation_id") != frozen.evaluation_id
        or worker_result.get("task_ref") != frozen.task_ref
        or type(worker_result.get("test_sample_count")) is not int
        or worker_result["test_sample_count"] != frozen.test_sample_count
        or frozen.test_sample_count <= 0
        or worker_result.get("device") not in ("cpu", "cuda")
    ):
        raise FinalEvaluationError("Final-evaluation worker result is invalid")
    _require_matching_evaluation_spec(spec, asdict(frozen), worker_result["device"])
    metrics = worker_result.get("metrics")
    errors = worker_result.get("errors")
    if not isinstance(metrics, Mapping) or not isinstance(errors, list):
        raise FinalEvaluationError("Final-evaluation metrics or errors are invalid")
    _validate_final_metrics(metrics, str(spec.get("primary_metric_ref") or ""))
    if not all(isinstance(item, Mapping) for item in errors):
        raise FinalEvaluationError("Final-evaluation error index is invalid")

    prefix = f"evaluations/runs/{frozen.evaluation_token}"
    metrics_record = artifacts.write_json(
        f"{prefix}/metrics.json",
        {
            "format": FINAL_EVALUATION_METRICS_FORMAT,
            "evaluation_id": frozen.evaluation_id,
            "purpose": "final_test",
            "metric_protocol_ref": spec["metric_protocol_ref"],
            "metric_protocol_version": spec["metric_protocol_version"],
            "primary_metric_ref": spec["primary_metric_ref"],
            "test_sample_count": frozen.test_sample_count,
            "metrics": dict(metrics),
        },
        producer="training_experiments.final_evaluation",
    )
    error_record = artifacts.write_json(
        f"{prefix}/errors.json",
        {
            "format": FINAL_EVALUATION_ERRORS_FORMAT,
            "evaluation_id": frozen.evaluation_id,
            "purpose": "final_test",
            "errors": [dict(item) for item in errors],
        },
        producer="training_experiments.final_evaluation",
    )
    created_at = _utc_now()
    result_record = artifacts.write_json(
        f"{prefix}/result.json",
        {
            "format": FINAL_EVALUATION_RESULT_FORMAT,
            "evaluation_id": frozen.evaluation_id,
            "state": "completed",
            "purpose": "final_test",
            "source_run_id": frozen.source_run_id,
            "task_ref": frozen.task_ref,
            "candidate_manifest_ref": frozen.candidate_manifest_ref,
            "candidate_manifest_digest": frozen.candidate_manifest_digest,
            "evaluation_spec_ref": frozen.spec_ref,
            "evaluation_spec_digest": frozen.spec_digest,
            "dataset_version_ref": frozen.dataset_version_ref,
            "dataset_version_digest": frozen.dataset_version_digest,
            "test_view_ref": frozen.test_view_ref,
            "test_view_digest": frozen.test_view_digest,
            "test_sample_count": frozen.test_sample_count,
            "metric_protocol_ref": spec["metric_protocol_ref"],
            "metric_protocol_version": spec["metric_protocol_version"],
            "primary_metric_ref": spec["primary_metric_ref"],
            "metrics_ref": metrics_record.artifact_ref,
            "metrics_digest": metrics_record.content_sha256,
            "error_index_ref": error_record.artifact_ref,
            "error_index_digest": error_record.content_sha256,
            "exposure_ref": frozen.exposure_ref,
            "exposure_digest": frozen.exposure_digest,
            "device": str(worker_result.get("device") or ""),
            "torch_version": str(worker_result.get("torch_version") or ""),
            "torchvision_version": str(
                worker_result.get("torchvision_version") or ""
            ),
            "created_at": created_at,
        },
        producer="training_experiments.final_evaluation",
    )
    return _result_from_manifest(
        artifacts,
        result_record.artifact_ref,
        result_record.content_sha256,
    )


def _result_from_manifest(
    artifacts: ArtifactStore,
    result_ref: str,
    result_digest: str,
) -> FinalEvaluationResult:
    manifest = _verified_mapping(
        artifacts,
        result_ref,
        result_digest,
        "EvaluationRun result",
    )
    if (
        manifest.get("format") != FINAL_EVALUATION_RESULT_FORMAT
        or manifest.get("state") != "completed"
        or manifest.get("purpose") != "final_test"
        or type(manifest.get("test_sample_count")) is not int
        or manifest["test_sample_count"] <= 0
        or manifest.get("device") not in ("cpu", "cuda")
    ):
        raise FinalEvaluationError("EvaluationRun result format is unsupported")
    metrics_ref = str(manifest.get("metrics_ref") or "")
    metrics_digest = str(manifest.get("metrics_digest") or "")
    error_ref = str(manifest.get("error_index_ref") or "")
    error_digest = str(manifest.get("error_index_digest") or "")
    metrics_payload = _verified_mapping(
        artifacts,
        metrics_ref,
        metrics_digest,
        "Final metrics",
    )
    errors_payload = _verified_mapping(
        artifacts,
        error_ref,
        error_digest,
        "Final error index",
    )
    metrics = metrics_payload.get("metrics")
    errors = errors_payload.get("errors")
    if (
        metrics_payload.get("format") != FINAL_EVALUATION_METRICS_FORMAT
        or errors_payload.get("format") != FINAL_EVALUATION_ERRORS_FORMAT
        or not isinstance(metrics, Mapping)
        or not isinstance(errors, list)
        or not all(isinstance(item, dict) for item in errors)
        or metrics_payload.get("evaluation_id") != manifest.get("evaluation_id")
        or errors_payload.get("evaluation_id") != manifest.get("evaluation_id")
        or metrics_payload.get("purpose") != "final_test"
        or errors_payload.get("purpose") != "final_test"
        or any(
            metrics_payload.get(field) != manifest.get(field)
            for field in (
                "test_sample_count",
                "metric_protocol_ref",
                "metric_protocol_version",
                "primary_metric_ref",
            )
        )
    ):
        raise FinalEvaluationError("EvaluationRun dependencies are invalid")
    _validate_final_metrics(metrics, str(manifest.get("primary_metric_ref") or ""))
    spec = _verified_mapping(
        artifacts,
        str(manifest.get("evaluation_spec_ref") or ""),
        str(manifest.get("evaluation_spec_digest") or ""),
        "EvaluationRun spec",
    )
    _require_matching_evaluation_spec(spec, manifest, manifest["device"])
    if any(
        spec.get(field) != manifest.get(field)
        for field in (
            "metric_protocol_ref", "metric_protocol_version", "primary_metric_ref"
        )
    ):
        raise FinalEvaluationError("Final metric protocol differs from the frozen spec")
    for ref_field, digest_field, label in (
        ("candidate_manifest_ref", "candidate_manifest_digest", "Candidate"),
        ("evaluation_spec_ref", "evaluation_spec_digest", "EvaluationRun spec"),
        ("dataset_version_ref", "dataset_version_digest", "DatasetVersion"),
        ("test_view_ref", "test_view_digest", "Locked test view"),
        ("exposure_ref", "exposure_digest", "Locked-test exposure"),
    ):
        if artifacts.current_digest(str(manifest.get(ref_field) or "")) != str(
            manifest.get(digest_field) or ""
        ):
            raise FinalEvaluationError(f"{label} digest changed")
    return FinalEvaluationResult(
        evaluation_id=str(manifest["evaluation_id"]),
        source_run_id=str(manifest["source_run_id"]),
        task_ref=str(manifest["task_ref"]),
        candidate_manifest_ref=str(manifest["candidate_manifest_ref"]),
        candidate_manifest_digest=str(manifest["candidate_manifest_digest"]),
        dataset_version_ref=str(manifest["dataset_version_ref"]),
        dataset_version_digest=str(manifest["dataset_version_digest"]),
        test_sample_count=int(manifest["test_sample_count"]),
        metric_protocol_ref=str(manifest["metric_protocol_ref"]),
        metric_protocol_version=str(manifest["metric_protocol_version"]),
        primary_metric_ref=str(manifest["primary_metric_ref"]),
        metrics_ref=metrics_ref,
        metrics_digest=metrics_digest,
        error_index_ref=error_ref,
        error_index_digest=error_digest,
        result_ref=result_ref,
        result_digest=result_digest,
        metrics=tuple(sorted((str(key), value) for key, value in metrics.items())),
        errors=tuple(dict(item) for item in errors),
        device=str(manifest.get("device") or ""),
        created_at=str(manifest.get("created_at") or ""),
    )


def load_final_evaluation_results(
    artifact_root: str | Path,
    *,
    candidate_manifest_ref: str | None = None,
    candidate_manifest_digest: str | None = None,
) -> tuple[FinalEvaluationResult, ...]:
    """Load completed evaluations; prepared/failed exposures remain separate evidence."""

    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    result_root = artifacts.root_dir / "evaluations" / "runs"
    results: list[FinalEvaluationResult] = []
    if not result_root.is_dir():
        return ()
    for path in result_root.glob("*/result.json"):
        result_ref = path.relative_to(artifacts.root_dir).as_posix()
        result_digest = artifacts.current_digest(result_ref)
        if result_digest is None:
            raise FinalEvaluationError(f"EvaluationRun result is missing: {result_ref}")
        result = _result_from_manifest(artifacts, result_ref, result_digest)
        if candidate_manifest_ref is not None and (
            result.candidate_manifest_ref != candidate_manifest_ref
            or result.candidate_manifest_digest != candidate_manifest_digest
        ):
            continue
        results.append(result)
    return tuple(
        sorted(
            results,
            key=lambda item: (item.created_at, item.evaluation_id),
            reverse=True,
        )
    )


def load_final_evaluation_result(
    artifact_root: str | Path,
    *,
    result_ref: str,
    result_digest: str,
) -> FinalEvaluationResult:
    """Load one exact EvaluationRun result and verify its immutable dependencies."""

    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    return _result_from_manifest(artifacts, result_ref, result_digest)


__all__ = [
    "FINAL_EVALUATION_ERRORS_FORMAT",
    "FINAL_EVALUATION_METRICS_FORMAT",
    "FINAL_EVALUATION_RESULT_FORMAT",
    "FINAL_EVALUATION_SPEC_FORMAT",
    "FinalEvaluationError",
    "FinalEvaluationRequest",
    "FinalEvaluationResult",
    "FrozenFinalEvaluation",
    "load_final_evaluation_result",
    "load_final_evaluation_results",
    "prepare_final_evaluation",
    "publish_final_evaluation_result",
]
