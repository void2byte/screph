"""Project-local promotion and portable export of trained model candidates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
import os
import logging
import json
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4

from project_core import ArtifactReader, ArtifactStore, canonical_json_bytes, sha256_bytes
from project_core.serialization import MAX_CANONICAL_JSON_BYTES
from schemas.contract_validation import contract_schema_errors

from .execution import TrainingExecutionEvidence
from .model_application import (
    create_model_application_profile,
    load_model_application_profile,
    suggested_model_application_values,
)
from .final_evaluation import load_final_evaluation_result
from .model_catalog import training_backend_for_model, training_model_definition
from .model_checkpoint_contract import CANDIDATE_FORMAT
from .training_output_verification import (
    TrainingOutputVerificationError,
    require_candidate_output_verification,
)
from .training_inputs import TrainingInputError, load_verified_training_experiment

logger = logging.getLogger(__name__)

PROMOTED_MODEL_FORMAT = "screph.promoted-image-model.v1"
PROMOTED_MODEL_REGISTRATION_FORMAT = "screph.promoted-image-model-registration.v1"
PROMOTED_MODEL_REGISTRATION_SCHEMA_RESOURCE = (
    "screph-promoted-model-registration-1.0.0.schema.json"
)
MODEL_EXPORT_SCHEMA_RESOURCE = "screph-promoted-model-export-2.0.0.schema.json"
MODEL_EVALUATION_EVIDENCE_FORMAT = "screph.model-evaluation-evidence.v1"
MODEL_EXPORT_FORMAT = "screph.promoted-image-model-export.v2"
_TASK_TOKENS = {
    "classification.single_label.v1": "classification",
    "detection.axis_aligned_boxes.v1": "detection",
    "segmentation.instance_masks.v1": "segmentation",
}


class ModelPromotionError(RuntimeError):
    pass


def _required_text(value: object, field_name: str, *, maximum: int) -> str:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a string")
    text = value.strip()
    if not text or len(text) > maximum:
        raise ValueError(f"{field_name} must contain 1..{maximum} characters")
    return text


def _optional_text(value: object, field_name: str, *, maximum: int) -> str:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a string")
    text = value.strip()
    if len(text) > maximum:
        raise ValueError(f"{field_name} must contain at most {maximum} characters")
    return text


@dataclass(frozen=True, slots=True)
class ModelPromotionRequest:
    artifact_root: str
    candidate_manifest_ref: str
    candidate_manifest_digest: str
    name: str
    model_description: str
    intended_use: str
    confidence_threshold: float
    note: str
    final_evaluation_result_ref: str | None = None
    final_evaluation_result_digest: str | None = None
    actor_ref: str = "actor:human:local"

    def __post_init__(self) -> None:
        _required_text(self.name, "name", maximum=160)
        _optional_text(
            self.model_description,
            "model_description",
            maximum=4000,
        )
        _optional_text(self.intended_use, "intended_use", maximum=4000)
        if not 0.0 <= float(self.confidence_threshold) <= 1.0:
            raise ValueError("confidence_threshold must be in 0..1")
        if type(self.note) is not str or len(self.note) > 8000:
            raise ValueError("note must contain at most 8000 characters")
        if (self.final_evaluation_result_ref is None) != (
            self.final_evaluation_result_digest is None
        ):
            raise ValueError("final evaluation result ref and digest must be paired")
        if self.final_evaluation_result_ref is not None and (
            not self.final_evaluation_result_ref.strip()
            or not self.final_evaluation_result_digest
            or not self.final_evaluation_result_digest.strip()
        ):
            raise ValueError("final evaluation result ref and digest must be non-empty")


@dataclass(frozen=True, slots=True)
class PromotedModel:
    model_id: str
    name: str
    task_ref: str
    manifest_ref: str
    manifest_digest: str
    model_card_ref: str
    model_card_digest: str
    checkpoint_ref: str
    checkpoint_digest: str
    evaluation_status: str
    evaluation_evidence_ref: str
    evaluation_evidence_digest: str
    confidence_threshold: float
    application_profile_ref: str
    application_profile_digest: str
    include_in_final_program: bool
    is_active: bool = False
    activation_error: str = ""


@dataclass(frozen=True, slots=True)
class PromotedModelCatalog:
    models: tuple[PromotedModel, ...]
    active_model_id: str | None


@dataclass(frozen=True, slots=True)
class ExportedModelBundle:
    model_id: str
    directory: str
    files: tuple[str, ...]


def promote_candidate(request: ModelPromotionRequest) -> PromotedModel:
    if not isinstance(request, ModelPromotionRequest):
        raise TypeError("request must be ModelPromotionRequest")
    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))
    candidate_bytes = artifacts.read_bytes(
        request.candidate_manifest_ref, max_bytes=MAX_CANONICAL_JSON_BYTES,
    )
    if sha256_bytes(candidate_bytes) != request.candidate_manifest_digest:
        raise ModelPromotionError("Candidate manifest digest changed")
    candidate = json.loads(candidate_bytes)
    if not isinstance(candidate, dict) or candidate.get("format") != CANDIDATE_FORMAT:
        raise ModelPromotionError("Candidate manifest format is unsupported")
    try:
        TrainingExecutionEvidence.from_document(candidate.get("execution"))
    except (TypeError, ValueError) as error:
        raise ModelPromotionError("Candidate execution evidence is invalid") from error
    task_ref = str(candidate.get("task_ref") or "")
    if task_ref not in _TASK_TOKENS:
        raise ModelPromotionError("Candidate task is unsupported")
    architecture = str(candidate.get("architecture") or "")
    try:
        model_definition = training_model_definition(task_ref, architecture)
        backend_definition = training_backend_for_model(task_ref, architecture)
    except ValueError as error:
        raise ModelPromotionError(str(error)) from error
    if candidate.get("backend_ref") != model_definition.backend_ref:
        raise ModelPromotionError("Candidate backend does not match its model")
    try:
        experiment = load_verified_training_experiment(
            artifacts, str(candidate.get("experiment_spec_ref") or ""),
            str(candidate.get("experiment_spec_digest") or ""), expected_task_ref=task_ref,
        )
    except TrainingInputError as error:
        raise ModelPromotionError(str(error)) from error
    if any(experiment.get(field) != candidate.get(field) for field in (
        "run_id", "dataset_version_ref", "dataset_version_digest",
    )):
        raise ModelPromotionError("ExperimentSpec does not match the candidate")
    for ref_field, digest_field in (
        ("checkpoint_ref", "checkpoint_digest"),
        ("metrics_ref", "metrics_digest"),
        ("dataset_version_ref", "dataset_version_digest"),
        ("experiment_spec_ref", "experiment_spec_digest"),
        ("base_model_ref", "base_model_digest"),
    ):
        artifact_ref = str(candidate.get(ref_field) or "")
        expected_digest = str(candidate.get(digest_field) or "")
        if artifacts.current_digest(artifact_ref) != expected_digest:
            raise ModelPromotionError(
                f"Candidate dependency digest changed: {artifact_ref}"
            )
    try:
        require_candidate_output_verification(artifacts, candidate)
    except TrainingOutputVerificationError as error:
        raise ModelPromotionError(str(error)) from error

    validation_metrics = artifacts.load_json(str(candidate["metrics_ref"]))
    if not isinstance(validation_metrics, dict):
        raise ModelPromotionError("Candidate validation metrics must be an object")
    portable_validation_metrics = {
        str(key): value
        for key, value in validation_metrics.items()
        if str(key) != "errors"
    }

    final_evaluation = None
    if request.final_evaluation_result_ref is not None:
        final_evaluation = load_final_evaluation_result(
            artifacts.root_dir,
            result_ref=request.final_evaluation_result_ref,
            result_digest=str(request.final_evaluation_result_digest),
        )
        if (
            final_evaluation.source_run_id != candidate.get("run_id")
            or final_evaluation.task_ref != task_ref
            or final_evaluation.candidate_manifest_ref != request.candidate_manifest_ref
            or final_evaluation.candidate_manifest_digest
            != request.candidate_manifest_digest
            or final_evaluation.dataset_version_ref
            != candidate.get("dataset_version_ref")
            or final_evaluation.dataset_version_digest
            != candidate.get("dataset_version_digest")
        ):
            raise ModelPromotionError(
                "Final EvaluationRun does not belong to this candidate"
            )

    model_token = uuid4().hex
    model_id = f"model:{model_token}"
    prefix = f"models/promoted/{model_token}"
    created_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    evaluation_status = (
        "final_test_completed"
        if final_evaluation is not None
        else "validation_only_prototype"
    )
    evidence_payload = {
        "format": MODEL_EVALUATION_EVIDENCE_FORMAT,
        "model_id": model_id,
        "evaluation_status": evaluation_status,
        "purpose": (
            "final_test" if final_evaluation is not None else "validation_diagnostic"
        ),
        "source_run_id": candidate["run_id"],
        "candidate_manifest_ref": request.candidate_manifest_ref,
        "candidate_manifest_digest": request.candidate_manifest_digest,
        "dataset_version_ref": candidate["dataset_version_ref"],
        "dataset_version_digest": candidate["dataset_version_digest"],
        "validation_metrics_ref": candidate["metrics_ref"],
        "validation_metrics_digest": candidate["metrics_digest"],
        "metrics": (
            dict(final_evaluation.metrics)
            if final_evaluation is not None
            else portable_validation_metrics
        ),
        "created_at": created_at,
    }
    if final_evaluation is not None:
        evidence_payload.update(
            {
                "evaluation_id": final_evaluation.evaluation_id,
                "final_evaluation_result_ref": final_evaluation.result_ref,
                "final_evaluation_result_digest": final_evaluation.result_digest,
                "final_metrics_ref": final_evaluation.metrics_ref,
                "final_metrics_digest": final_evaluation.metrics_digest,
                "metric_protocol_ref": final_evaluation.metric_protocol_ref,
                "metric_protocol_version": final_evaluation.metric_protocol_version,
                "primary_metric_ref": final_evaluation.primary_metric_ref,
                "test_sample_count": final_evaluation.test_sample_count,
            }
        )
    evaluation_evidence = artifacts.write_json(
        f"{prefix}/evaluation-evidence.json",
        evidence_payload,
        producer="training_experiments.model_promotion",
    )
    known_limitations = [
        (
            "Final metrics describe one locked test split and do not establish "
            "performance outside its data distribution."
            if final_evaluation is not None
            else "No locked-test EvaluationRun was attached; reported metrics are "
            "validation diagnostics, so this model remains a prototype."
        ),
        "Class performance depends on the representativeness and correctness of labels.",
    ]
    model_card = artifacts.write_json(
        f"{prefix}/model-card.json",
        {
            "format": "screph.model-card.v1",
            "model_id": model_id,
            "name": request.name.strip(),
            "task_ref": candidate["task_ref"],
            "intended_use": request.intended_use.strip(),
            "not_intended_use": (
                "Do not treat recorded metrics as evidence for unrelated data, "
                "safety-critical use, or unseen operating conditions."
            ),
            "known_limitations": known_limitations,
            "confidence_threshold": float(request.confidence_threshold),
            "human_note": request.note.strip(),
            "source_run_id": candidate["run_id"],
            "experiment_spec_ref": candidate["experiment_spec_ref"],
            "experiment_spec_digest": candidate["experiment_spec_digest"],
            "dataset_version_ref": candidate["dataset_version_ref"],
            "dataset_version_digest": candidate["dataset_version_digest"],
            "evaluation_status": evaluation_status,
            "evaluation_evidence_ref": evaluation_evidence.artifact_ref,
            "evaluation_evidence_digest": evaluation_evidence.content_sha256,
            "validation_metrics_ref": candidate["metrics_ref"],
            "validation_metrics_digest": candidate["metrics_digest"],
            "architecture": candidate["architecture"],
            "backend_ref": candidate["backend_ref"],
            "backend_version": candidate["backend_version"],
            "pretrained": bool(candidate.get("pretrained", False)),
            "license_evidence": {
                "architecture_code": backend_definition.architecture_license,
                "training_backend": backend_definition.backend_license,
                "base_weights": (
                    "locally installed verified weights"
                    if bool(candidate.get("pretrained", False))
                    else "none; initialized by the recorded run seed"
                ),
                "trained_output": backend_definition.trained_output_terms,
            },
            "promoted_by_actor_ref": request.actor_ref,
            "created_at": created_at,
        },
        producer="training_experiments.model_promotion",
    )
    manifest = artifacts.write_json(
        f"{prefix}/manifest.json",
        {
            "format": PROMOTED_MODEL_FORMAT,
            "model_id": model_id,
            "name": request.name.strip(),
            "task_ref": candidate["task_ref"],
            "architecture": candidate["architecture"],
            "backend_ref": candidate["backend_ref"],
            "backend_version": candidate["backend_version"],
            "checkpoint_ref": candidate["checkpoint_ref"],
            "checkpoint_digest": candidate["checkpoint_digest"],
            "model_card_ref": model_card.artifact_ref,
            "model_card_digest": model_card.content_sha256,
            "source_candidate_ref": request.candidate_manifest_ref,
            "source_candidate_digest": request.candidate_manifest_digest,
            "experiment_spec_ref": candidate["experiment_spec_ref"],
            "experiment_spec_digest": candidate["experiment_spec_digest"],
            "evaluation_status": evaluation_status,
            "evaluation_evidence_ref": evaluation_evidence.artifact_ref,
            "evaluation_evidence_digest": evaluation_evidence.content_sha256,
            "created_at": created_at,
        },
        producer="training_experiments.model_promotion",
    )
    application_profile = create_model_application_profile(
        artifact_root=artifacts.root_dir,
        model_id=model_id,
        task_ref=task_ref,
        model_manifest_ref=manifest.artifact_ref,
        model_manifest_digest=manifest.content_sha256,
        values=suggested_model_application_values(
            task_ref=task_ref,
            model_description=request.model_description,
        ),
        actor_ref=request.actor_ref,
    )
    # This immutable marker is the publication commit.  Readers intentionally
    # ignore a manifest/profile pair until this final write succeeds, so a
    # failed promotion cannot poison the whole promoted-model catalog.
    registration_payload = {
        "format": PROMOTED_MODEL_REGISTRATION_FORMAT,
        "model_id": model_id,
        "task_ref": task_ref,
        "manifest_ref": manifest.artifact_ref,
        "manifest_digest": manifest.content_sha256,
        "application_profile_ref": application_profile.artifact_ref,
        "created_at": created_at,
    }
    registration_errors = contract_schema_errors(
        PROMOTED_MODEL_REGISTRATION_SCHEMA_RESOURCE,
        registration_payload,
    )
    if registration_errors:
        raise ModelPromotionError(
            "Promoted model registration contract is invalid: "
            + "; ".join(registration_errors)
        )
    artifacts.write_json(
        f"{prefix}/registration.json",
        registration_payload,
        producer="training_experiments.model_promotion",
    )
    promoted = PromotedModel(
        model_id=model_id,
        name=request.name.strip(),
        task_ref=task_ref,
        manifest_ref=manifest.artifact_ref,
        manifest_digest=manifest.content_sha256,
        model_card_ref=model_card.artifact_ref,
        model_card_digest=model_card.content_sha256,
        checkpoint_ref=str(candidate["checkpoint_ref"]),
        checkpoint_digest=str(candidate["checkpoint_digest"]),
        evaluation_status=evaluation_status,
        evaluation_evidence_ref=evaluation_evidence.artifact_ref,
        evaluation_evidence_digest=evaluation_evidence.content_sha256,
        confidence_threshold=float(request.confidence_threshold),
        application_profile_ref=application_profile.artifact_ref,
        application_profile_digest=application_profile.artifact_digest,
        include_in_final_program=(
            application_profile.values.include_in_final_program
        ),
    )
    task_token = _TASK_TOKENS[task_ref]
    pointer_ref = f"models/active-{task_token}.json"
    pointer_payload = {
        "format": "screph.active-image-model.v1",
        "task_ref": task_ref,
        "model_id": model_id,
        "manifest_ref": manifest.artifact_ref,
        "manifest_digest": manifest.content_sha256,
        "updated_at": created_at,
    }
    try:
        current_pointer_digest = artifacts.current_digest(pointer_ref)
        if current_pointer_digest is None:
            artifacts.write_json(
                pointer_ref,
                pointer_payload,
                producer="training_experiments.model_promotion",
            )
        else:
            artifacts.replace_json(
                pointer_ref,
                pointer_payload,
                expected_current_digest=current_pointer_digest,
                producer="training_experiments.model_promotion",
            )
    except Exception as error:
        # registration.json is the publication commit.  Pointer activation is
        # a separate recoverable action exposed by the existing "Make active"
        # GUI control, so report the exact partial outcome instead of claiming
        # that publication failed.
        logger.exception("Promoted model was published but not activated")
        return replace(
            promoted,
            activation_error=str(error) or type(error).__name__,
        )
    return replace(promoted, is_active=True)


def load_promoted_model_catalog(
    artifact_root: str | Path,
    *,
    task_ref: str,
) -> PromotedModelCatalog:
    if task_ref not in _TASK_TOKENS:
        raise ValueError(f"Unsupported model task: {task_ref}")
    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    active_model_id: str | None = None
    active_manifest_ref: str | None = None
    active_manifest_digest: str | None = None
    task_token = _TASK_TOKENS[task_ref]
    pointer_ref = f"models/active-{task_token}.json"
    pointer_digest = artifacts.current_digest(pointer_ref)
    if pointer_digest is not None:
        pointer = artifacts.load_json(pointer_ref)
        if (
            not isinstance(pointer, dict)
            or pointer.get("format") != "screph.active-image-model.v1"
            or pointer.get("task_ref") != task_ref
        ):
            raise ModelPromotionError("Active model pointer format is unsupported")
        active_model_id = str(pointer.get("model_id") or "") or None
        active_manifest_ref = str(pointer.get("manifest_ref") or "") or None
        active_manifest_digest = str(pointer.get("manifest_digest") or "") or None
        if not active_model_id or not active_manifest_ref or not active_manifest_digest:
            raise ModelPromotionError("Active model pointer is incomplete")
        if artifacts.current_digest(active_manifest_ref) != active_manifest_digest:
            raise ModelPromotionError("Active model manifest digest changed")

    models: list[PromotedModel] = []
    promoted_root = artifacts.root_dir / "models" / "promoted"
    if promoted_root.is_dir():
        for registration_path in sorted(
            promoted_root.glob("*/registration.json"),
            key=lambda item: item.as_posix().casefold(),
        ):
            registration_ref = registration_path.relative_to(
                artifacts.root_dir
            ).as_posix()
            if artifacts.current_digest(registration_ref) is None:
                raise ModelPromotionError(
                    f"Promoted model registration disappeared: {registration_ref}"
                )
            registration = artifacts.load_json(registration_ref)
            registration_errors = (
                contract_schema_errors(
                    PROMOTED_MODEL_REGISTRATION_SCHEMA_RESOURCE,
                    registration,
                )
                if isinstance(registration, dict)
                else ("$: payload must be an object",)
            )
            if (
                not isinstance(registration, dict)
                or registration.get("format")
                != PROMOTED_MODEL_REGISTRATION_FORMAT
                or registration_errors
            ):
                raise ModelPromotionError(
                    "Promoted model registration is invalid: "
                    f"{registration_ref}"
                )
            if registration.get("task_ref") != task_ref:
                continue
            manifest_ref = str(registration.get("manifest_ref") or "")
            expected_manifest_digest = str(
                registration.get("manifest_digest") or ""
            )
            manifest_digest = artifacts.current_digest(manifest_ref)
            if manifest_digest != expected_manifest_digest:
                raise ModelPromotionError(
                    "Registered model manifest digest changed: "
                    f"{manifest_ref}"
                )
            manifest = artifacts.load_json(manifest_ref)
            if (
                manifest_digest is None
                or not isinstance(manifest, dict)
                or manifest.get("format") != PROMOTED_MODEL_FORMAT
                or manifest.get("model_id") != registration.get("model_id")
                or manifest.get("task_ref") != registration.get("task_ref")
            ):
                raise ModelPromotionError(
                    f"Promoted model manifest is invalid: {manifest_ref}"
                )
            if manifest.get("task_ref") != task_ref:
                continue
            dependencies = (
                ("model_card_ref", "model_card_digest"),
                ("checkpoint_ref", "checkpoint_digest"),
                ("evaluation_evidence_ref", "evaluation_evidence_digest"),
            )
            for ref_field, digest_field in dependencies:
                if artifacts.current_digest(str(manifest[ref_field])) != str(
                    manifest[digest_field]
                ):
                    raise ModelPromotionError(
                        f"Promoted model dependency changed: {manifest[ref_field]}"
                    )
            model_card = artifacts.load_json(str(manifest["model_card_ref"]))
            if (
                not isinstance(model_card, dict)
                or model_card.get("format") != "screph.model-card.v1"
                or model_card.get("model_id") != manifest.get("model_id")
                or model_card.get("task_ref") != task_ref
                or model_card.get("evaluation_status")
                != manifest.get("evaluation_status")
                or model_card.get("evaluation_evidence_ref")
                != manifest.get("evaluation_evidence_ref")
                or model_card.get("evaluation_evidence_digest")
                != manifest.get("evaluation_evidence_digest")
            ):
                raise ModelPromotionError(
                    f"Promoted model card is invalid: {manifest['model_card_ref']}"
                )
            evidence = artifacts.load_json(
                str(manifest["evaluation_evidence_ref"])
            )
            evaluation_status = str(manifest.get("evaluation_status") or "")
            if (
                not isinstance(evidence, dict)
                or evidence.get("format") != MODEL_EVALUATION_EVIDENCE_FORMAT
                or evidence.get("model_id") != manifest.get("model_id")
                or evidence.get("evaluation_status") != evaluation_status
                or evaluation_status
                not in {"final_test_completed", "validation_only_prototype"}
            ):
                raise ModelPromotionError(
                    "Promoted model evaluation evidence is invalid: "
                    f"{manifest['evaluation_evidence_ref']}"
                )
            confidence_threshold = model_card.get("confidence_threshold")
            if (
                isinstance(confidence_threshold, bool)
                or not isinstance(confidence_threshold, (int, float))
                or not 0.0 <= float(confidence_threshold) <= 1.0
            ):
                raise ModelPromotionError(
                    f"Promoted model threshold is invalid: {manifest['model_card_ref']}"
                )
            application_profile = load_model_application_profile(
                artifact_root=artifacts.root_dir,
                model_id=str(manifest["model_id"]),
                task_ref=task_ref,
                model_manifest_ref=manifest_ref,
                model_manifest_digest=manifest_digest,
            )
            if application_profile is None:
                raise ModelPromotionError(
                    "Promoted model application profile is missing: "
                    f"{manifest['model_id']}"
                )
            if application_profile.artifact_ref != str(
                registration.get("application_profile_ref") or ""
            ):
                raise ModelPromotionError(
                    "Promoted model registration references another "
                    "application profile"
                )
            models.append(
                PromotedModel(
                    model_id=str(manifest["model_id"]),
                    name=str(manifest["name"]),
                    task_ref=task_ref,
                    manifest_ref=manifest_ref,
                    manifest_digest=manifest_digest,
                    model_card_ref=str(manifest["model_card_ref"]),
                    model_card_digest=str(manifest["model_card_digest"]),
                    checkpoint_ref=str(manifest["checkpoint_ref"]),
                    checkpoint_digest=str(manifest["checkpoint_digest"]),
                    evaluation_status=evaluation_status,
                    evaluation_evidence_ref=str(manifest["evaluation_evidence_ref"]),
                    evaluation_evidence_digest=str(
                        manifest["evaluation_evidence_digest"]
                    ),
                    confidence_threshold=float(confidence_threshold),
                    application_profile_ref=application_profile.artifact_ref,
                    application_profile_digest=application_profile.artifact_digest,
                    include_in_final_program=(
                        application_profile.values.include_in_final_program
                    ),
                    is_active=(str(manifest["model_id"]) == active_model_id),
                )
            )
    if active_model_id is not None:
        active_model = next(
            (model for model in models if model.model_id == active_model_id),
            None,
        )
        if active_model is None:
            raise ModelPromotionError(
                "Active model pointer references an unknown model"
            )
        if (
            active_model.manifest_ref != active_manifest_ref
            or active_model.manifest_digest != active_manifest_digest
        ):
            raise ModelPromotionError("Active model pointer does not match its model")
    return PromotedModelCatalog(tuple(models), active_model_id)


def set_active_promoted_model(
    artifact_root: str | Path,
    *,
    model_id: str,
    task_ref: str,
) -> PromotedModel:
    """Select an already-published model as the active model for its task."""

    catalog = load_promoted_model_catalog(artifact_root, task_ref=task_ref)
    model = next(
        (item for item in catalog.models if item.model_id == model_id),
        None,
    )
    if model is None:
        raise ModelPromotionError(
            "Cannot activate an unknown promoted model for this task"
        )
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    pointer_ref = f"models/active-{_TASK_TOKENS[task_ref]}.json"
    pointer_payload = {
        "format": "screph.active-image-model.v1",
        "task_ref": task_ref,
        "model_id": model.model_id,
        "manifest_ref": model.manifest_ref,
        "manifest_digest": model.manifest_digest,
        "updated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    current_digest = artifacts.current_digest(pointer_ref)
    if current_digest is None:
        artifacts.write_json(
            pointer_ref,
            pointer_payload,
            producer="training_experiments.model_promotion",
        )
    else:
        artifacts.replace_json(
            pointer_ref,
            pointer_payload,
            expected_current_digest=current_digest,
            producer="training_experiments.model_promotion",
        )
    return replace(model, is_active=True, activation_error="")


def export_promoted_model(
    model: PromotedModel,
    *,
    artifact_root: str | Path,
    destination_parent: str | Path,
) -> ExportedModelBundle:
    if not isinstance(model, PromotedModel):
        raise TypeError("model must be PromotedModel")
    from .model_deployment import materialize_model_deployment_object

    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    parent = Path(destination_parent).resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("destination_parent must be an existing directory")
    model_token = model.model_id.split(":", 1)[-1]
    final = parent / f"screph-model-{model_token}"
    if final.exists():
        raise FileExistsError(final)
    staging = tempfile.TemporaryDirectory(
        prefix=".screph-model-export-", dir=parent
    )
    published = False
    try:
        temporary = Path(staging.name) / "model"
        deployment = materialize_model_deployment_object(
            model,
            artifact_root=artifacts.root_dir,
            destination=temporary,
        )
        profile = load_model_application_profile(
            artifact_root=artifacts.root_dir,
            model_id=model.model_id,
            task_ref=model.task_ref,
            model_manifest_ref=model.manifest_ref,
            model_manifest_digest=model.manifest_digest,
        )
        if profile is None:
            raise ModelPromotionError("Promoted model application profile is missing")
        shutil.copyfile(
            artifacts.resolve_ref(profile.artifact_ref),
            temporary / "application-profile.json",
        )
        if artifacts.current_digest(profile.artifact_ref) != (
            profile.artifact_digest
        ):
            raise ModelPromotionError(
                "Model application profile changed during export"
            )
        export_document = {
            "format": MODEL_EXPORT_FORMAT,
            "model_id": model.model_id,
            "name": model.name,
            "task_ref": model.task_ref,
            "evaluation_status": model.evaluation_status,
            "deployment_ref": "deployment.json",
            "deployment_digest": deployment.deployment_digest,
            "checkpoint_ref": "model.pt",
            "checkpoint_digest": model.checkpoint_digest,
            "application_profile_ref": "application-profile.json",
            "application_profile_digest": profile.artifact_digest,
            "application_profile_revision": profile.revision,
            "include_in_final_program": (
                profile.values.include_in_final_program
            ),
        }
        export_errors = contract_schema_errors(
            MODEL_EXPORT_SCHEMA_RESOURCE,
            export_document,
        )
        if export_errors:
            raise ModelPromotionError(
                "Promoted model export contract is invalid: "
                + "; ".join(export_errors)
            )
        (temporary / "export.json").write_bytes(
            canonical_json_bytes(export_document)
        )
        files = tuple(sorted(path.name for path in temporary.iterdir() if path.is_file()))
        result = ExportedModelBundle(
            model_id=model.model_id,
            directory=str(final),
            files=files,
        )
        os.replace(temporary, final)
        published = True
        return result
    finally:
        try:
            staging.cleanup()
        except OSError:
            logger.warning(
                "Model export staging cleanup failed: %s (published=%s)",
                staging.name, published, exc_info=True,
            )


__all__ = [
    "CANDIDATE_FORMAT",
    "MODEL_EVALUATION_EVIDENCE_FORMAT",
    "MODEL_EXPORT_SCHEMA_RESOURCE",
    "PROMOTED_MODEL_REGISTRATION_FORMAT",
    "PROMOTED_MODEL_REGISTRATION_SCHEMA_RESOURCE",
    "PROMOTED_MODEL_FORMAT",
    "ExportedModelBundle",
    "ModelPromotionError",
    "ModelPromotionRequest",
    "PromotedModel",
    "PromotedModelCatalog",
    "export_promoted_model",
    "load_promoted_model_catalog",
    "promote_candidate",
    "set_active_promoted_model",
]
