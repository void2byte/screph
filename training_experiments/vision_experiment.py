"""Publish an immutable, evidence-linked image-training experiment."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from project_core import ArtifactStore
from .training_inputs import require_exact_training_binding

from .contracts import require_valid_experiment_spec
from .model_catalog import (
    supported_model_architectures,
    training_backend_for_model,
    training_model_definition,
    validate_training_model_image_size,
)

EXPERIMENT_SPEC_SCHEMA_ID = (
    "https://screph.local/schemas/screph-experiment-spec-1.0.0.schema.json"
)
MAX_VISION_WALL_SECONDS = 7 * 24 * 60 * 60
MAX_VISION_OUTPUT_BYTES = 20 * 1024 * 1024 * 1024
_SUPPORTED_TASKS = {
    "classification.single_label.v1",
    "detection.axis_aligned_boxes.v1",
    "segmentation.instance_masks.v1",
}
_TASK_TOKENS = {
    "classification.single_label.v1": "classification",
    "detection.axis_aligned_boxes.v1": "detection",
    "segmentation.instance_masks.v1": "segmentation",
}


@dataclass(frozen=True, slots=True)
class VisionExperimentRequest:
    task_ref: str
    artifact_root: str
    run_token: str
    run_id: str
    dataset_version_ref: str
    dataset_version_digest: str
    training_view_ref: str
    training_view_digest: str
    split_ref: str
    split_digest: str
    architecture: str
    pretrained: bool
    base_checkpoint_path: str
    torch_version: str
    backend_ref: str
    backend_version: str
    python_version: str
    resolved_device: str
    upstream_weights_digest: str | None
    upstream_weights_filename: str | None
    epochs: int
    batch_size: int
    learning_rate: float
    image_size: int
    seed: int
    augmentation: bool
    runtime_distribution_scope: str = "project-local managed runtime"

    def __post_init__(self) -> None:
        if self.task_ref not in _SUPPORTED_TASKS:
            raise ValueError(f"Unsupported image-training task: {self.task_ref}")
        if self.architecture not in supported_model_architectures(self.task_ref):
            raise ValueError(
                f"Architecture {self.architecture!r} does not support {self.task_ref}"
            )
        backend = training_backend_for_model(self.task_ref, self.architecture)
        if self.backend_ref != backend.backend_ref:
            raise ValueError("backend_ref does not match the selected model")
        validate_training_model_image_size(
            self.task_ref,
            self.architecture,
            self.image_size,
        )
        if not self.backend_version:
            raise ValueError("backend_version is required")
        if self.runtime_distribution_scope not in {
            "project-local managed runtime",
            "externally-managed Ray worker runtime",
        }:
            raise ValueError("runtime_distribution_scope is invalid")


@dataclass(frozen=True, slots=True)
class FrozenVisionExperiment:
    experiment_id: str
    experiment_ref: str
    experiment_digest: str
    base_model_ref: str
    base_model_digest: str
    backend_ref: str
    backend_version: str
    resolved_device: str
    max_wall_seconds: int
    max_output_bytes: int


def _license_link(
    record,
    *,
    subject_kind: str,
    subject_ref: str,
    subject_revision: str,
    evidence_source_ref: str,
    scopes: tuple[str, ...],
) -> dict[str, object]:
    return {
        "evidence_ref": record.artifact_ref,
        "evidence_sha256": record.content_sha256,
        "subject_kind": subject_kind,
        "subject_ref": subject_ref,
        "subject_revision": subject_revision,
        "evidence_source_ref": evidence_source_ref,
        "scopes": list(sorted(scopes)),
    }


def publish_vision_experiment(
    request: VisionExperimentRequest,
) -> FrozenVisionExperiment:
    if not isinstance(request, VisionExperimentRequest):
        raise TypeError("request must be VisionExperimentRequest")
    if request.resolved_device not in {"cpu", "cuda"}:
        raise ValueError("resolved_device must be cpu or cuda")
    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))
    require_exact_training_binding(
        artifacts, task_ref=request.task_ref,
        dataset_version_ref=request.dataset_version_ref,
        dataset_version_digest=request.dataset_version_digest,
        training_view_ref=request.training_view_ref, training_view_digest=request.training_view_digest,
        split_ref=request.split_ref, split_digest=request.split_digest,
    )

    is_detection = request.task_ref == "detection.axis_aligned_boxes.v1"
    is_segmentation = request.task_ref == "segmentation.instance_masks.v1"
    is_object_task = is_detection or is_segmentation
    task_token = _TASK_TOKENS[request.task_ref]
    model_definition = training_model_definition(
        request.task_ref,
        request.architecture,
    )
    backend_definition = training_backend_for_model(
        request.task_ref,
        request.architecture,
    )
    prefix = f"experiments/runs/{request.run_token}"
    created_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    base = artifacts.write_file(
        f"{prefix}/base-model.pt",
        Path(request.base_checkpoint_path).resolve(strict=True),
        media_type="application/octet-stream",
        file_ext="pt",
        producer="training_experiments.vision_experiment",
        metadata={
            "architecture": request.architecture,
            "pretrained": request.pretrained,
        },
    )
    model_ref = f"{model_definition.model_ref}-{request.run_token}"
    model_revision = base.content_sha256
    architecture_evidence = artifacts.write_json(
        f"{prefix}/evidence/architecture-license.json",
        {
            "format": "screph.license-evidence.v1",
            "subject_kind": "model_architecture",
            "subject_ref": model_ref,
            "subject_revision": model_revision,
            "component": f"{model_definition.provider}::{request.architecture}",
            "declared_license": backend_definition.architecture_license,
            "evidence_url": backend_definition.architecture_license_url,
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )
    if request.pretrained:
        weights_status = "verified_upstream_pretrained_weights_require_terms_review"
        weights_source = f"license-source:{model_definition.provider}-weight-metadata"
        weights_scopes = ("trained_output_terms", "use")
    else:
        weights_status = "screph_seeded_initialization_without_upstream_weights"
        weights_source = "license-source:screph-generated-weights"
        weights_scopes = ("modify", "trained_output_terms", "use")
    weights_evidence = artifacts.write_json(
        f"{prefix}/evidence/base-weights-license.json",
        {
            "format": "screph.license-evidence.v1",
            "subject_kind": "model_weights",
            "subject_ref": model_ref,
            "subject_revision": model_revision,
            "status": weights_status,
            "pretrained": request.pretrained,
            "upstream_weights_digest": request.upstream_weights_digest,
            "upstream_weights_filename": request.upstream_weights_filename,
            "base_model_digest": base.content_sha256,
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )

    runtime_profile_ref = f"runtime-profile:ml-runtime-{request.run_token}"
    runtime_profile = artifacts.write_json(
        f"{prefix}/runtime-profile.json",
        {
            "format": "screph.ml-runtime-profile.v1",
            "runtime_profile_ref": runtime_profile_ref,
            "python_version": request.python_version,
            "torch_version": request.torch_version,
            "backend_ref": request.backend_ref,
            "backend_version": request.backend_version,
            "device": request.resolved_device,
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )
    backend_ref = request.backend_ref
    backend_version = request.backend_version
    backend_evidence = artifacts.write_json(
        f"{prefix}/evidence/backend-license.json",
        {
            "format": "screph.license-evidence.v1",
            "subject_kind": "backend_code",
            "subject_ref": backend_ref,
            "subject_revision": backend_version,
            "component": backend_definition.runtime_distribution,
            "declared_license": backend_definition.backend_license,
            "evidence_url": backend_definition.backend_license_url,
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )
    runtime_evidence = artifacts.write_json(
        f"{prefix}/evidence/runtime-distribution-license.json",
        {
            "format": "screph.license-evidence.v1",
            "subject_kind": "runtime_distribution",
            "subject_ref": runtime_profile_ref,
            "subject_revision": runtime_profile.content_sha256,
            "components": {
                "python": request.python_version,
                "torch": request.torch_version,
                "training_backend": (
                    f"{backend_definition.runtime_distribution}=={request.backend_version}"
                ),
            },
            "distribution_scope": request.runtime_distribution_scope,
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )

    augmentation_ref = f"augmentation.{task_token}-{request.run_token}.json"
    augmentation = artifacts.write_json(
        augmentation_ref,
        {
            "format": f"screph.{task_token}-augmentation.v1",
            "augmentation_ref": augmentation_ref,
            "enabled": request.augmentation,
            "operations": (
                (
                    [
                        {"kind": "horizontal_flip", "probability": 0.5},
                        {
                            "kind": "color_jitter",
                            "brightness": 0.08,
                            "contrast": 0.08,
                        },
                    ]
                    if is_object_task
                    else [
                        {
                            "kind": "random_resized_crop",
                            "scale": [0.85, 1.0],
                            "ratio": [0.9, 1.1],
                        },
                        {
                            "kind": "color_jitter",
                            "brightness": 0.08,
                            "contrast": 0.08,
                        },
                    ]
                )
                if request.augmentation
                else []
            ),
            "horizontal_flip": bool(is_object_task and request.augmentation),
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )
    disposition = artifacts.write_json(
        f"{prefix}/output-disposition.json",
        {
            "format": "screph.training-output-disposition.v1",
            "decision": "project_local_only",
            "reason": (
                "Conservative default until dataset and any upstream pretrained-weight "
                "obligations are explicitly reviewed for redistribution."
            ),
            "pretrained": request.pretrained,
            "created_at": created_at,
        },
        producer="training_experiments.vision_experiment",
    )

    experiment_id = f"experiment:{request.run_token}"
    payload = {
        "$schema": EXPERIMENT_SPEC_SCHEMA_ID,
        "json_role": "training_experiment_spec",
        "schema_version": "1.0.0",
        "canonical_profile": "screph.canonical-json.v1",
        "experiment_id": experiment_id,
        "run_id": request.run_id,
        "task_ref": request.task_ref,
        "dataset_version_ref": request.dataset_version_ref,
        "dataset_version_digest": request.dataset_version_digest,
        "training_data_view": {
            "materialization_ref": request.training_view_ref,
            "materialization_digest": request.training_view_digest,
            "split_assignment_ref": request.split_ref,
            "split_assignment_digest": request.split_digest,
            "allowed_split_roles": ["train", "validation"],
            "test_access": "denied",
        },
        "base_model": {
            "model_ref": model_ref,
            "model_revision": model_revision,
            "source_ref": (
                f"model-source:{model_definition.provider}-verified-local-cache"
                if request.pretrained
                else "model-source:screph-seeded-initializer"
            ),
            "artifact_ref": base.artifact_ref,
            "content_sha256": base.content_sha256,
            "license_evidence": {
                "architecture": _license_link(
                    architecture_evidence,
                    subject_kind="model_architecture",
                    subject_ref=model_ref,
                    subject_revision=model_revision,
                    evidence_source_ref=(
                        f"license-source:{model_definition.provider}-architecture"
                    ),
                    scopes=("modify", "study", "use"),
                ),
                "weights": _license_link(
                    weights_evidence,
                    subject_kind="model_weights",
                    subject_ref=model_ref,
                    subject_revision=model_revision,
                    evidence_source_ref=weights_source,
                    scopes=weights_scopes,
                ),
            },
            "trust_state": "verified_import",
        },
        "backend": {
            "backend_ref": backend_ref,
            "backend_version": backend_version,
            "runtime_profile_ref": runtime_profile_ref,
            "runtime_profile_artifact_ref": runtime_profile.artifact_ref,
            "runtime_profile_digest": runtime_profile.content_sha256,
            "license_evidence": {
                "backend_code": _license_link(
                    backend_evidence,
                    subject_kind="backend_code",
                    subject_ref=backend_ref,
                    subject_revision=backend_version,
                    evidence_source_ref=(
                        f"license-source:{model_definition.provider}-backend"
                    ),
                    scopes=(
                        "modify",
                        "runtime_distribution",
                        "source_distribution",
                        "study",
                        "use",
                    ),
                ),
                "runtime_distribution": _license_link(
                    runtime_evidence,
                    subject_kind="runtime_distribution",
                    subject_ref=runtime_profile_ref,
                    subject_revision=runtime_profile.content_sha256,
                    evidence_source_ref="sbom:screph-ml-runtime",
                    scopes=("runtime_distribution", "use"),
                ),
            },
        },
        "recipe": {
            "recipe_ref": f"recipe:{task_token}-{request.run_token}",
            "recipe_version": "1.0.0",
            "image_size_px": request.image_size,
            "batch_policy": {"kind": "fixed", "batch_size": request.batch_size},
            "epochs": request.epochs,
            "patience_epochs": 0,
            "optimizer": "adamw",
            "initial_learning_rate": request.learning_rate,
            "deterministic": True,
            "augmentation_recipe_ref": augmentation_ref,
            "augmentation_recipe_digest": augmentation.content_sha256,
            "checkpoint_interval_epochs": 1,
            "evaluation_interval_epochs": 1,
        },
        "evaluator": {
            "evaluator_ref": f"evaluator:screph-{task_token}",
            "evaluator_version": "1.0.0",
            "metric_protocol_ref": (
                "metrics:instance-segmentation-mask-map"
                if is_segmentation
                else (
                    "metrics:detection-map50-precision-recall"
                    if is_detection
                    else "metrics:classification-accuracy-macro-f1"
                )
            ),
            "metric_protocol_version": "1.0.0",
            "primary_metric_ref": (
                "metric:mask-map50"
                if is_segmentation
                else "metric:map50" if is_detection else "metric:accuracy"
            ),
            "primary_metric_direction": "maximize",
            "evaluation_purpose": "candidate_selection",
            "allowed_split_roles": ["validation"],
        },
        "resource_limits": {
            "device_policy": request.resolved_device,
            "max_wall_seconds": MAX_VISION_WALL_SECONDS,
            "max_disk_bytes": MAX_VISION_OUTPUT_BYTES,
            "data_worker_count": 0,
        },
        "output_policy": {
            "keep_best_checkpoints": 1,
            "keep_last_checkpoint": True,
            "export_variants": ["native"],
        },
        "effective_output_disposition": {
            "disposition_ref": disposition.artifact_ref,
            "disposition_digest": disposition.content_sha256,
            "decision": "project_local_only",
            "policy_ref": "license-policy:screph-training-v1",
            "policy_revision": "1.0.0",
        },
        "seed": request.seed,
        "created_by_actor_ref": "actor:human:local",
        "created_at": created_at,
    }
    require_valid_experiment_spec(payload)
    experiment = artifacts.write_json(
        f"{prefix}/experiment-spec.json",
        payload,
        producer="training_experiments.vision_experiment",
    )
    return FrozenVisionExperiment(
        experiment_id=experiment_id,
        experiment_ref=experiment.artifact_ref,
        experiment_digest=experiment.content_sha256,
        base_model_ref=base.artifact_ref,
        base_model_digest=base.content_sha256,
        backend_ref=backend_ref,
        backend_version=backend_version,
        resolved_device=request.resolved_device,
        max_wall_seconds=MAX_VISION_WALL_SECONDS,
        max_output_bytes=MAX_VISION_OUTPUT_BYTES,
    )


__all__ = [
    "FrozenVisionExperiment",
    "MAX_VISION_OUTPUT_BYTES",
    "MAX_VISION_WALL_SECONDS",
    "VisionExperimentRequest",
    "publish_vision_experiment",
]
