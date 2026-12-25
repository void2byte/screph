"""Self-contained, content-addressed deployment objects for promoted image models."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Mapping

from project_core import ArtifactReader, canonical_json_bytes, validate_sha256_digest
from schemas.contract_validation import contract_schema_errors

from .candidate_runtime import CANDIDATE_FORMAT, MINIMUM_DETECTION_SCORE
from .model_application import (
    ModelApplicationProfile,
    load_model_application_profile,
)
from .model_catalog import (
    TORCHVISION_BACKEND_REF,
    ULTRALYTICS_BACKEND_REF,
    supported_model_architectures,
    training_backend_for_model,
    training_model_definition,
)
from .model_promotion import (
    MODEL_EVALUATION_EVIDENCE_FORMAT,
    PROMOTED_MODEL_FORMAT,
    PromotedModel,
    load_promoted_model_catalog,
)
from .vision_preprocessing import IMAGENET_MEAN, IMAGENET_STD

MODEL_DEPLOYMENT_FORMAT = "screph.image-model-deployment.v1"
MODEL_DEPLOYMENT_SCHEMA_RESOURCE = "screph-image-model-deployment-1.0.0.schema.json"
MODEL_DEPLOYMENT_INDEX_FORMAT = "screph.image-model-deployment-index.v1"
MODEL_DEPLOYMENT_INDEX_SCHEMA_RESOURCE = (
    "screph-image-model-deployment-index-1.0.0.schema.json"
)
MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE = "ml_model_deployment_index"

_TASKS = (
    "classification.single_label.v1",
    "detection.axis_aligned_boxes.v1",
    "segmentation.instance_masks.v1",
)
_OBJECT_TOKEN = re.compile(r"^[0-9a-f]{64}$")


class ModelDeploymentError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class MaterializedModelDeployment:
    model_id: str
    task_ref: str
    directory: Path
    deployment_path: Path
    deployment_digest: str
    checkpoint_path: Path


@dataclass(frozen=True, slots=True)
class MaterializedModelDeploymentIndex:
    root: Path
    index_path: Path
    index_bytes: bytes
    models: tuple[MaterializedModelDeployment, ...]


def _selected_active_models(artifacts: ArtifactReader) -> tuple[tuple[PromotedModel, ModelApplicationProfile], ...]:
    selected: list[tuple[PromotedModel, ModelApplicationProfile]] = []
    for task_ref in _TASKS:
        catalog = load_promoted_model_catalog(artifacts.root_dir, task_ref=task_ref)
        if catalog.active_model_id is None:
            continue
        model = next(
            item for item in catalog.models if item.model_id == catalog.active_model_id
        )
        profile = load_model_application_profile(
            artifact_root=artifacts.root_dir,
            model_id=model.model_id,
            task_ref=model.task_ref,
            model_manifest_ref=model.manifest_ref,
            model_manifest_digest=model.manifest_digest,
        )
        if profile is None:
            raise ModelDeploymentError(
                f"Promoted model application profile is missing: {model.model_id}"
            )
        if profile.values.include_in_final_program:
            selected.append((model, profile))
    return tuple(sorted(selected, key=lambda item: item[0].task_ref))


def _model_index_entry(
    model: PromotedModel, profile: ModelApplicationProfile, object_ref: str, deployment_digest: str,
) -> dict[str, object]:
    return {
        "model_id": model.model_id,
        "name": model.name,
        "task_ref": model.task_ref,
        "evaluation_status": model.evaluation_status,
        "application_profile_ref": profile.artifact_ref,
        "application_profile_digest": profile.artifact_digest,
        "application": {
            "revision": profile.revision,
            "model_description": profile.values.model_description,
            "program_role": profile.values.program_role,
            "input_source": profile.values.input_source,
            "output_usage": profile.values.output_usage,
            "uncertainty_policy": profile.values.uncertainty_policy,
            "execution_constraints": profile.values.execution_constraints,
            "agent_notes": profile.values.agent_notes,
        },
        "deployment_ref": f"{object_ref}/deployment.json",
        "deployment_digest": deployment_digest,
        "checkpoint_ref": f"{object_ref}/model.pt",
        "checkpoint_digest": model.checkpoint_digest,
    }


def inspect_active_model_deployments(
    *, artifact_root: str | Path,
) -> tuple[tuple[PromotedModel, PreparedModelDeploymentInputs, dict[str, object]], ...]:
    """Enumerate verified opted-in inputs; never stage checkpoints or create caches."""
    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    results = []
    for model, profile in _selected_active_models(artifacts):
        if artifacts.current_digest(profile.artifact_ref) != profile.artifact_digest:
            raise ModelDeploymentError("Model application profile changed during handoff")
        prepared = prepare_model_deployment_inputs(model, artifact_root=artifacts.root_dir)
        if artifacts.current_digest(profile.artifact_ref) != profile.artifact_digest:
            raise ModelDeploymentError("Model application profile changed during handoff")
        entry = _model_index_entry(model, profile, "models/" + model.model_id.replace(":", "_"),
                                  "sha256:" + hashlib.sha256(prepared.deployment_bytes).hexdigest())
        results.append((model, prepared, entry))
    return tuple(results)


def materialize_active_model_deployments(
    *,
    artifact_root: str | Path,
    destination_root: str | Path,
    project_id: str,
    workspace_relative_root: str = "",
) -> MaterializedModelDeploymentIndex | None:
    """Publish only active models explicitly selected for the final program."""

    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    selected = _selected_active_models(artifacts)
    root = Path(os.path.abspath(os.fspath(destination_root)))
    if not selected:
        return None

    if root.exists() and (not root.is_dir() or root.is_symlink()):
        raise ModelDeploymentError("Model deployment root must be a regular directory")
    root.mkdir(parents=True, exist_ok=True)
    objects_root = root / "objects"
    if objects_root.exists() and (
        not objects_root.is_dir() or objects_root.is_symlink()
    ):
        raise ModelDeploymentError(
            "Model deployment objects root must be a regular directory"
        )
    objects_root.mkdir(exist_ok=True)

    materialized: list[MaterializedModelDeployment] = []
    index_models: list[dict[str, object]] = []
    selected_object_tokens: set[str] = set()
    relative_root = Path(workspace_relative_root).as_posix().strip("/")
    if relative_root == ".":
        relative_root = ""
    for model, profile in sorted(selected, key=lambda item: item[0].task_ref):
        if artifacts.current_digest(profile.artifact_ref) != profile.artifact_digest:
            raise ModelDeploymentError(
                f"Model application profile changed during handoff: {model.model_id}"
            )
        object_token = validate_sha256_digest(model.manifest_digest).split(":", 1)[1]
        selected_object_tokens.add(object_token)
        destination = objects_root / object_token
        deployment = materialize_model_deployment_object(
            model,
            artifact_root=artifacts.root_dir,
            destination=destination,
        )
        materialized.append(deployment)
        object_ref = "/".join(
            part for part in (relative_root, "objects", object_token) if part
        )
        index_models.append(_model_index_entry(model, profile, object_ref, deployment.deployment_digest))
    index_document = {
        "format": MODEL_DEPLOYMENT_INDEX_FORMAT,
        "project_id": str(project_id),
        "model_count": len(index_models),
        "models": index_models,
    }
    index_errors = contract_schema_errors(
        MODEL_DEPLOYMENT_INDEX_SCHEMA_RESOURCE,
        index_document,
    )
    if index_errors:
        raise ModelDeploymentError(
            "Model deployment index contract is invalid: " + "; ".join(index_errors)
        )
    _validate_deployment_index_semantics(index_document)
    index_bytes = canonical_json_bytes(index_document)
    index_path = root / "index.json"
    _atomic_write(index_path, index_bytes)
    _prune_unreferenced_model_objects(objects_root, selected_object_tokens)
    return MaterializedModelDeploymentIndex(
        root=root.resolve(strict=True),
        index_path=index_path.resolve(strict=True),
        index_bytes=index_bytes,
        models=tuple(materialized),
    )


def _validate_deployment_index_semantics(
    document: Mapping[str, object],
) -> None:
    models = document.get("models")
    if not isinstance(models, list):
        raise ModelDeploymentError("Model deployment index models are invalid")
    if document.get("model_count") != len(models):
        raise ModelDeploymentError(
            "Model deployment index count differs from its model list"
        )
    model_ids: set[str] = set()
    task_refs: set[str] = set()
    artifact_refs: set[str] = set()
    for raw_model in models:
        if not isinstance(raw_model, dict):
            raise ModelDeploymentError("Model deployment index entry is invalid")
        model_id = str(raw_model.get("model_id") or "")
        task_ref = str(raw_model.get("task_ref") or "")
        if model_id in model_ids:
            raise ModelDeploymentError(
                "Model deployment index contains duplicate model ids"
            )
        if task_ref in task_refs:
            raise ModelDeploymentError(
                "Model deployment index contains duplicate task slots"
            )
        model_ids.add(model_id)
        task_refs.add(task_ref)
        for field in ("application_profile_ref", "deployment_ref", "checkpoint_ref"):
            artifact_ref = str(raw_model.get(field) or "")
            if artifact_ref in artifact_refs:
                raise ModelDeploymentError(
                    "Model deployment index reuses an artifact reference"
                )
            artifact_refs.add(artifact_ref)


@dataclass(frozen=True, slots=True)
class PreparedModelDeploymentInputs:
    deployment_bytes: bytes
    files: tuple[tuple[str, Path, str, int], ...]


def prepare_model_deployment_inputs(model: PromotedModel, *, artifact_root: str | Path) -> PreparedModelDeploymentInputs:
    """Verify exact promoted closure and render its adapter without copying inputs."""
    if not isinstance(model, PromotedModel):
        raise TypeError("model must be a PromotedModel")
    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    payloads, recorded_training_runtime, validation_metrics_digest, candidate = (
        _deployment_sources(artifacts, model)
    )
    recipe = candidate.get("recipe")
    if not isinstance(recipe, Mapping):
        raise ModelDeploymentError("Candidate model has no recorded training recipe")
    image_size = recipe.get("image_size")
    if type(image_size) is not int or image_size < 1:
        raise ModelDeploymentError("Candidate model image size is invalid")
    class_ids = candidate.get("class_ids")
    class_names = candidate.get("class_names")
    if (
        not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or not class_ids
        or len(class_ids) != len(class_names)
    ):
        raise ModelDeploymentError("Candidate class mapping is invalid")
    architecture = str(candidate.get("architecture") or "")
    backend_ref = str(candidate.get("backend_ref") or "")
    try:
        model_definition = training_model_definition(model.task_ref, architecture)
        backend_definition = training_backend_for_model(model.task_ref, architecture)
    except ValueError as error:
        raise ModelDeploymentError(str(error)) from error
    if model_definition.backend_ref != backend_ref:
        raise ModelDeploymentError("Candidate backend does not match its architecture")
    runtime_dependencies = (
        ["torch", "torchvision", "numpy", "Pillow"]
        if backend_ref == TORCHVISION_BACKEND_REF
        else ["torch", "ultralytics", "numpy", "Pillow"]
    )
    file_entries: list[dict[str, object]] = []
    for name, source_ref, expected_digest in payloads:
        source = artifacts.resolve_ref(source_ref)
        if not source.is_file() or source.is_symlink():
            raise ModelDeploymentError(
                f"Promoted model dependency is not a regular file: {source_ref}"
            )
        file_entries.append(
            {
                "path": name,
                "sha256": expected_digest,
                "size_bytes": source.stat().st_size,
            }
        )
    deployment_document = {
        "format": MODEL_DEPLOYMENT_FORMAT,
        "model_id": model.model_id,
        "name": model.name,
        "task_ref": model.task_ref,
        "evaluation_status": model.evaluation_status,
        "confidence_threshold": model.confidence_threshold,
        "runtime": {
            "framework": "pytorch",
            "model_library": backend_definition.provider,
            "serialization": "state_dict_checkpoint",
            "architecture": candidate.get("architecture"),
            "image_size": image_size,
            "classes": [
                {"class_id": str(class_id), "name": str(class_name)}
                for class_id, class_name in zip(
                    class_ids,
                    class_names,
                    strict=True,
                )
            ],
            "checkpoint_loading": {
                "map_location": "cpu",
                "weights_only": True,
                "state_dict_key": "state_dict",
                "strict": True,
            },
            "recorded_training_runtime": recorded_training_runtime,
            "model_construction": _model_construction_contract(
                model.task_ref,
                architecture=architecture,
                backend_ref=backend_ref,
                image_size=image_size,
                class_count=len(class_ids),
            ),
            "preprocessing": _preprocessing_contract(
                model.task_ref,
                architecture=architecture,
                backend_ref=backend_ref,
                image_size=image_size,
            ),
            "output_contract": _output_contract(
                model.task_ref,
                class_count=len(class_ids),
                confidence_threshold=model.confidence_threshold,
            ),
            "reference_implementation": (
                "runtime.ml.inference_service." "ImageModelInferenceService"
            ),
            "runtime_dependencies": runtime_dependencies,
        },
        "provenance": {
            "promoted_manifest_digest": model.manifest_digest,
            "model_card_digest": model.model_card_digest,
            "evaluation_evidence_digest": model.evaluation_evidence_digest,
            "candidate_manifest_digest": payloads[0][2],
            "checkpoint_digest": model.checkpoint_digest,
            "validation_metrics_digest": validation_metrics_digest,
        },
        "files": sorted(file_entries, key=lambda item: str(item["path"])),
    }
    deployment_errors = contract_schema_errors(
        MODEL_DEPLOYMENT_SCHEMA_RESOURCE,
        deployment_document,
    )
    if deployment_errors:
        raise ModelDeploymentError(
            "Model deployment contract is invalid: " + "; ".join(deployment_errors)
        )
    _validate_deployment_document_semantics(deployment_document)
    deployment_bytes = canonical_json_bytes(deployment_document)
    verified_files = []
    for name, source_ref, expected_digest in payloads:
        source = artifacts.resolve_ref(source_ref)
        if _file_digest(source) != expected_digest:
            raise ModelDeploymentError(f"Promoted model dependency changed: {source_ref}")
        size = next(int(entry["size_bytes"]) for entry in file_entries if entry["path"] == name)
        if source.stat().st_size != size:
            raise ModelDeploymentError(f"Promoted model dependency size changed: {source_ref}")
        verified_files.append((name, source, expected_digest, size))
    return PreparedModelDeploymentInputs(deployment_bytes, tuple(verified_files))


def materialize_model_deployment_object(
    model: PromotedModel,
    *,
    artifact_root: str | Path,
    destination: str | Path,
) -> MaterializedModelDeployment:
    """Create or validate one immutable technical model object."""

    prepared = prepare_model_deployment_inputs(model, artifact_root=artifact_root)
    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    deployment_bytes = prepared.deployment_bytes
    payloads = tuple((name, source.relative_to(artifacts.root_dir).as_posix(), digest)
                     for name, source, digest, _size in prepared.files)
    file_entries = [{"path": name, "sha256": digest, "size_bytes": size}
                    for name, _source, digest, size in prepared.files]
    final = Path(os.path.abspath(os.fspath(destination)))
    if final.exists():
        for _name, source_ref, expected_digest in payloads:
            if _file_digest(artifacts.resolve_ref(source_ref)) != expected_digest:
                raise ModelDeploymentError(
                    f"Promoted model dependency changed: {source_ref}"
                )
        return _validate_materialized_object(
            final,
            model,
            expected_deployment_bytes=deployment_bytes,
        )
    parent = final.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".model-object-", dir=parent) as raw_temp:
        temporary = Path(raw_temp)
        trusted_files: dict[str, tuple[str, int]] = {}
        for name, source_ref, expected_digest in payloads:
            source = artifacts.resolve_ref(source_ref)
            target = temporary / name
            expected_size = next(
                int(entry["size_bytes"])
                for entry in file_entries
                if entry["path"] == name
            )
            _copy_file_verified_once(
                source,
                target,
                expected_digest=expected_digest,
                expected_size=expected_size,
                source_ref=source_ref,
            )
            trusted_files[name] = (expected_digest, expected_size)
        _atomic_write(temporary / "deployment.json", deployment_bytes)
        os.replace(temporary, final)
    return _validate_materialized_object(
        final,
        model,
        expected_deployment_bytes=deployment_bytes,
        trusted_files=trusted_files,
    )


def _deployment_sources(
    artifacts: ArtifactReader,
    model: PromotedModel,
) -> tuple[tuple[tuple[str, str, str], ...], dict[str, str], str, dict[str, object]]:
    manifest = _load_verified_json(
        artifacts,
        model.manifest_ref,
        model.manifest_digest,
        label="Promoted model manifest",
    )
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != PROMOTED_MODEL_FORMAT
        or manifest.get("model_id") != model.model_id
        or manifest.get("task_ref") != model.task_ref
    ):
        raise ModelDeploymentError("Promoted model manifest is invalid")
    candidate_ref = str(manifest.get("source_candidate_ref") or "")
    candidate_digest = str(manifest.get("source_candidate_digest") or "")
    if any(
        manifest.get(ref_field) != expected_ref
        or manifest.get(digest_field) != expected_digest
        for ref_field, digest_field, expected_ref, expected_digest in (
            (
                "checkpoint_ref",
                "checkpoint_digest",
                model.checkpoint_ref,
                model.checkpoint_digest,
            ),
            (
                "model_card_ref",
                "model_card_digest",
                model.model_card_ref,
                model.model_card_digest,
            ),
            (
                "evaluation_evidence_ref",
                "evaluation_evidence_digest",
                model.evaluation_evidence_ref,
                model.evaluation_evidence_digest,
            ),
        )
    ):
        raise ModelDeploymentError(
            "Promoted model dependencies differ from its manifest"
        )
    candidate = _load_verified_json(
        artifacts,
        candidate_ref,
        candidate_digest,
        label="Promoted model candidate",
    )
    model_card = _load_verified_json(
        artifacts,
        model.model_card_ref,
        model.model_card_digest,
        label="Promoted model card",
    )
    evidence = _load_verified_json(
        artifacts,
        model.evaluation_evidence_ref,
        model.evaluation_evidence_digest,
        label="Promoted model evaluation evidence",
    )
    if (
        not isinstance(candidate, dict)
        or candidate.get("format") != CANDIDATE_FORMAT
        or candidate.get("task_ref") != model.task_ref
        or candidate.get("checkpoint_ref") != model.checkpoint_ref
        or candidate.get("checkpoint_digest") != model.checkpoint_digest
    ):
        raise ModelDeploymentError("Promoted model candidate is invalid")
    metrics_ref = str(candidate.get("metrics_ref") or "")
    metrics_digest = str(candidate.get("metrics_digest") or "")
    metrics = _load_verified_json(
        artifacts,
        metrics_ref,
        metrics_digest,
        label="Promoted model validation metrics",
    )
    if not isinstance(metrics, dict):
        raise ModelDeploymentError("Validation metrics must be an object")
    runtime_fields = {
        "python_version": metrics.get("python_version"),
        "torch_version": metrics.get("torch_version"),
        "backend_ref": metrics.get("backend_ref"),
        "backend_version": metrics.get("backend_version"),
        "device": metrics.get("device"),
    }
    if any(
        type(value) is not str or not value.strip() for value in runtime_fields.values()
    ):
        raise ModelDeploymentError(
            "Validation metrics do not identify the training runtime"
        )
    recorded_runtime = {
        field: str(value).strip() for field, value in runtime_fields.items()
    }
    if (
        not isinstance(model_card, dict)
        or model_card.get("format") != "screph.model-card.v1"
        or model_card.get("model_id") != model.model_id
        or model_card.get("task_ref") != model.task_ref
    ):
        raise ModelDeploymentError("Promoted model card is invalid")
    if (
        not isinstance(evidence, dict)
        or evidence.get("format") != MODEL_EVALUATION_EVIDENCE_FORMAT
        or evidence.get("model_id") != model.model_id
    ):
        raise ModelDeploymentError("Promoted model evaluation evidence is invalid")
    return (
        (
            ("candidate-model.json", candidate_ref, candidate_digest),
            (
                "evaluation-evidence.json",
                model.evaluation_evidence_ref,
                model.evaluation_evidence_digest,
            ),
            ("model-card.json", model.model_card_ref, model.model_card_digest),
            ("model.pt", model.checkpoint_ref, model.checkpoint_digest),
            ("promoted-manifest.json", model.manifest_ref, model.manifest_digest),
        ),
        recorded_runtime,
        metrics_digest,
        candidate,
    )


def _validate_deployment_document_semantics(
    document: Mapping[str, object],
) -> None:
    task_ref = str(document.get("task_ref") or "")
    runtime = document.get("runtime")
    provenance = document.get("provenance")
    files = document.get("files")
    if (
        not isinstance(runtime, Mapping)
        or not isinstance(provenance, Mapping)
        or not isinstance(files, list)
    ):
        raise ModelDeploymentError("Model deployment semantic structure is invalid")
    expected_architectures = {
        candidate_task: set(supported_model_architectures(candidate_task))
        for candidate_task in _TASKS
    }
    expected_output_kind = {
        "classification.single_label.v1": "ranked_single_label_classification",
        "detection.axis_aligned_boxes.v1": "axis_aligned_detections",
        "segmentation.instance_masks.v1": "instance_masks",
    }
    if str(runtime.get("architecture") or "") not in expected_architectures.get(
        task_ref,
        set(),
    ):
        raise ModelDeploymentError("Model deployment architecture/task mismatch")
    model_definition = training_model_definition(
        task_ref,
        str(runtime["architecture"]),
    )
    backend_definition = training_backend_for_model(
        task_ref,
        str(runtime["architecture"]),
    )
    recorded_runtime = runtime.get("recorded_training_runtime")
    if (
        runtime.get("model_library") != backend_definition.provider
        or not isinstance(recorded_runtime, Mapping)
        or recorded_runtime.get("backend_ref") != model_definition.backend_ref
    ):
        raise ModelDeploymentError("Model deployment backend is inconsistent")
    expected_dependencies = (
        ["torch", "torchvision", "numpy", "Pillow"]
        if model_definition.backend_ref == TORCHVISION_BACKEND_REF
        else ["torch", "ultralytics", "numpy", "Pillow"]
    )
    if runtime.get("runtime_dependencies") != expected_dependencies:
        raise ModelDeploymentError("Model deployment dependencies are inconsistent")
    output = runtime.get("output_contract")
    if not isinstance(output, Mapping) or output.get(
        "kind"
    ) != expected_output_kind.get(task_ref):
        raise ModelDeploymentError("Model deployment output/task mismatch")
    classes = runtime.get("classes")
    if not isinstance(classes, list):
        raise ModelDeploymentError("Model deployment classes are invalid")
    class_ids = [str(item.get("class_id") or "") for item in classes]
    if len(class_ids) != len(set(class_ids)):
        raise ModelDeploymentError("Model deployment contains duplicate class ids")

    by_name = {
        str(item.get("path") or ""): item for item in files if isinstance(item, Mapping)
    }
    required_names = {
        "candidate-model.json",
        "evaluation-evidence.json",
        "model-card.json",
        "model.pt",
        "promoted-manifest.json",
    }
    if len(by_name) != len(files) or set(by_name) != required_names:
        raise ModelDeploymentError("Model deployment file closure is invalid")
    digest_links = {
        "candidate-model.json": "candidate_manifest_digest",
        "evaluation-evidence.json": "evaluation_evidence_digest",
        "model-card.json": "model_card_digest",
        "model.pt": "checkpoint_digest",
        "promoted-manifest.json": "promoted_manifest_digest",
    }
    for name, provenance_field in digest_links.items():
        if by_name[name].get("sha256") != provenance.get(provenance_field):
            raise ModelDeploymentError(
                f"Model deployment provenance does not match {name}"
            )


def _validate_materialized_object(
    root: Path,
    model: PromotedModel,
    *,
    expected_deployment_bytes: bytes,
    trusted_files: Mapping[str, tuple[str, int]] | None = None,
) -> MaterializedModelDeployment:
    if not root.is_dir() or root.is_symlink():
        raise ModelDeploymentError("Model deployment object is not a regular directory")
    deployment_path = root / "deployment.json"
    if not deployment_path.is_file() or deployment_path.is_symlink():
        raise ModelDeploymentError("Model deployment document is not a regular file")
    try:
        deployment_bytes = deployment_path.read_bytes()
        document = json.loads(deployment_bytes)
    except (OSError, json.JSONDecodeError) as error:
        raise ModelDeploymentError(
            "Model deployment document cannot be read"
        ) from error
    if deployment_bytes != expected_deployment_bytes:
        raise ModelDeploymentError("Model deployment document changed")
    if (
        not isinstance(document, dict)
        or document.get("format") != MODEL_DEPLOYMENT_FORMAT
        or document.get("model_id") != model.model_id
        or document.get("task_ref") != model.task_ref
        or not isinstance(document.get("files"), list)
    ):
        raise ModelDeploymentError("Model deployment document is invalid")
    expected_file_names = {"deployment.json"}
    for entry in document["files"]:
        if not isinstance(entry, dict) or set(entry) != {
            "path",
            "sha256",
            "size_bytes",
        }:
            raise ModelDeploymentError("Model deployment file entry is invalid")
        relative = Path(str(entry["path"]))
        if relative.is_absolute() or len(relative.parts) != 1:
            raise ModelDeploymentError("Model deployment file path is invalid")
        if relative.name in expected_file_names:
            raise ModelDeploymentError("Model deployment file path is duplicated")
        expected_file_names.add(relative.name)
    actual_files = {child.name: child for child in root.iterdir()}
    if set(actual_files) != expected_file_names or any(
        not child.is_file() or child.is_symlink() for child in actual_files.values()
    ):
        raise ModelDeploymentError("Model deployment object file set changed")
    for entry in document["files"]:
        relative = Path(str(entry["path"]))
        path = root / relative
        expected = (str(entry["sha256"]), int(entry["size_bytes"]))
        trusted = (
            trusted_files.get(relative.name) if trusted_files is not None else None
        )
        if path.stat().st_size != expected[1] or (
            trusted != expected and _file_digest(path) != expected[0]
        ):
            raise ModelDeploymentError(f"Model deployment file changed: {relative}")
    provenance = document.get("provenance")
    if (
        not isinstance(provenance, dict)
        or provenance.get("promoted_manifest_digest") != model.manifest_digest
        or provenance.get("checkpoint_digest") != model.checkpoint_digest
    ):
        raise ModelDeploymentError("Model deployment provenance is invalid")
    checkpoint_path = root / "model.pt"
    return MaterializedModelDeployment(
        model_id=model.model_id,
        task_ref=model.task_ref,
        directory=root.resolve(strict=True),
        deployment_path=deployment_path.resolve(strict=True),
        deployment_digest=("sha256:" + hashlib.sha256(deployment_bytes).hexdigest()),
        checkpoint_path=checkpoint_path.resolve(strict=True),
    )


def _load_verified_json(
    artifacts: ArtifactReader,
    artifact_ref: str,
    expected_digest: str,
    *,
    label: str,
) -> dict[str, object]:
    try:
        raw = artifacts.read_bytes(artifact_ref, max_bytes=16 * 1024 * 1024)
    except Exception as error:
        raise ModelDeploymentError(f"{label} cannot be read") from error
    actual_digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    if actual_digest != expected_digest:
        raise ModelDeploymentError(f"{label} digest changed")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ModelDeploymentError(f"{label} is not valid JSON") from error
    if not isinstance(document, dict):
        raise ModelDeploymentError(f"{label} must be an object")
    return document


def _copy_file_verified_once(
    source: Path,
    target: Path,
    *,
    expected_digest: str,
    expected_size: int,
    source_ref: str,
) -> None:
    try:
        before = source.stat()
        if source.is_symlink() or not source.is_file():
            raise OSError("not a regular file")
        if int(before.st_size) != expected_size:
            raise ModelDeploymentError(
                f"Promoted model dependency size changed: {source_ref}"
            )
        digest = hashlib.sha256()
        copied = 0
        with source.open("rb") as input_stream, target.open("wb") as output_stream:
            opened = os.fstat(input_stream.fileno())
            if int(opened.st_size) != expected_size:
                raise ModelDeploymentError(
                    f"Promoted model dependency changed before copy: {source_ref}"
                )
            while chunk := input_stream.read(1024 * 1024):
                copied += len(chunk)
                digest.update(chunk)
                output_stream.write(chunk)
            output_stream.flush()
            os.fsync(output_stream.fileno())
            after_handle = os.fstat(input_stream.fileno())
        after = source.stat()
    except ModelDeploymentError:
        raise
    except OSError as error:
        raise ModelDeploymentError(
            f"Promoted model dependency changed while copying: {source_ref}"
        ) from error
    actual_digest = "sha256:" + digest.hexdigest()
    if (
        source.is_symlink()
        or copied != expected_size
        or int(after_handle.st_size) != expected_size
        or int(after.st_size) != expected_size
        or actual_digest != expected_digest
    ):
        raise ModelDeploymentError(
            f"Promoted model dependency changed while copying: {source_ref}"
        )


def _model_construction_contract(
    task_ref: str,
    *,
    architecture: str,
    backend_ref: str,
    image_size: int,
    class_count: int,
) -> dict[str, object]:
    if backend_ref == ULTRALYTICS_BACKEND_REF:
        if task_ref == "detection.axis_aligned_boxes.v1" and architecture in {
            "yolo11n",
            "yolo11s",
            "yolo11m",
        }:
            factory = "ultralytics.nn.tasks.DetectionModel"
        elif (
            task_ref == "detection.axis_aligned_boxes.v1"
            and architecture == "rtdetr-l"
        ):
            factory = "ultralytics.nn.tasks.RTDETRDetectionModel"
        elif task_ref == "segmentation.instance_masks.v1" and architecture in {
            "yolo11n-seg",
            "yolo11s-seg",
        }:
            factory = "ultralytics.nn.tasks.SegmentationModel"
        else:
            raise ModelDeploymentError(
                f"Unsupported Ultralytics architecture: {task_ref}, {architecture}"
            )
        return {
            "factory": factory,
            "factory_kwargs": {
                "cfg": "checkpoint.model_yaml",
                "ch": 3,
                "nc": class_count,
            },
            "head_replacements": [],
            "load_order": "construct_from_safe_yaml_then_load_state_dict",
        }
    if backend_ref != TORCHVISION_BACKEND_REF:
        raise ModelDeploymentError(f"Unsupported training backend: {backend_ref}")
    if task_ref == "classification.single_label.v1":
        head_path = {
            "mobilenet_v3_small": "classifier.3",
            "resnet18": "fc",
            "resnet50": "fc",
            "efficientnet_b0": "classifier.1",
            "efficientnet_v2_s": "classifier.1",
            "convnext_tiny": "classifier.2",
            "swin_v2_t": "head",
        }.get(architecture)
        if head_path is None:
            raise ModelDeploymentError(
                f"Unsupported classification architecture: {architecture}"
            )
        return {
            "factory": f"torchvision.models.{architecture}",
            "factory_kwargs": {"weights": None},
            "head_replacements": [
                {
                    "path": head_path,
                    "constructor": "torch.nn.Linear",
                    "in_features": "existing_layer.in_features",
                    "out_features": class_count,
                }
            ],
            "load_order": "construct_replace_heads_then_load_state_dict",
        }
    if task_ref == "detection.axis_aligned_boxes.v1":
        faster_rcnn_architectures = {
            "fasterrcnn_mobilenet_v3_large_320_fpn",
            "fasterrcnn_resnet50_fpn_v2",
        }
        if architecture in faster_rcnn_architectures:
            return {
                "factory": f"torchvision.models.detection.{architecture}",
                "factory_kwargs": {
                    "weights": None,
                    "weights_backbone": None,
                    "min_size": image_size,
                    "max_size": image_size,
                },
                "head_replacements": [
                    {
                        "path": "roi_heads.box_predictor",
                        "constructor": (
                            "torchvision.models.detection.faster_rcnn."
                            "FastRCNNPredictor"
                        ),
                        "in_features": "roi_heads.box_predictor.cls_score.in_features",
                        "num_classes_including_background": class_count + 1,
                    }
                ],
                "runtime_settings": {
                    "roi_heads.score_thresh": MINIMUM_DETECTION_SCORE,
                },
                "load_order": "construct_replace_heads_then_load_state_dict",
            }
        if architecture == "ssdlite320_mobilenet_v3_large":
            return {
                "factory": "torchvision.models.detection.ssdlite320_mobilenet_v3_large",
                "factory_kwargs": {
                    "weights": None,
                    "weights_backbone": None,
                },
                "fixed_input_size": [320, 320],
                "head_replacements": [
                    {
                        "path": "head.classification_head.module_list[*][-1]",
                        "constructor": "torch.nn.Conv2d",
                        "out_channels": "anchors_per_location * (class_count + 1)",
                        "num_classes_including_background": class_count + 1,
                    }
                ],
                "runtime_settings": {"score_thresh": MINIMUM_DETECTION_SCORE},
                "load_order": "construct_replace_heads_then_load_state_dict",
            }
        if architecture in {
            "retinanet_resnet50_fpn_v2",
            "fcos_resnet50_fpn",
        }:
            return {
                "factory": f"torchvision.models.detection.{architecture}",
                "factory_kwargs": {
                    "weights": None,
                    "weights_backbone": None,
                    "min_size": image_size,
                    "max_size": image_size,
                },
                "head_replacements": [
                    {
                        "path": "head.classification_head.cls_logits",
                        "constructor": "torch.nn.Conv2d",
                        "out_channels": "num_anchors * class_count",
                        "num_foreground_classes": class_count,
                    }
                ],
                "runtime_settings": {"score_thresh": MINIMUM_DETECTION_SCORE},
                "output_label_adapter": "zero_based_backend_to_one_based_screph",
                "load_order": "construct_replace_heads_then_load_state_dict",
            }
        raise ModelDeploymentError(
            f"Unsupported detection architecture: {architecture}"
        )
    if task_ref == "segmentation.instance_masks.v1":
        if architecture not in {
            "maskrcnn_resnet50_fpn",
            "maskrcnn_resnet50_fpn_v2",
        }:
            raise ModelDeploymentError(
                f"Unsupported segmentation architecture: {architecture}"
            )
        return {
            "factory": f"torchvision.models.detection.{architecture}",
            "factory_kwargs": {
                "weights": None,
                "weights_backbone": None,
                "min_size": image_size,
                "max_size": image_size,
            },
            "head_replacements": [
                {
                    "path": "roi_heads.box_predictor",
                    "constructor": (
                        "torchvision.models.detection.faster_rcnn." "FastRCNNPredictor"
                    ),
                    "in_features": "roi_heads.box_predictor.cls_score.in_features",
                    "num_classes_including_background": class_count + 1,
                },
                {
                    "path": "roi_heads.mask_predictor",
                    "constructor": (
                        "torchvision.models.detection.mask_rcnn.MaskRCNNPredictor"
                    ),
                    "in_channels": "roi_heads.mask_predictor.conv5_mask.in_channels",
                    "hidden_layer": 256,
                    "num_classes_including_background": class_count + 1,
                },
            ],
            "runtime_settings": {
                "roi_heads.score_thresh": MINIMUM_DETECTION_SCORE,
            },
            "load_order": "construct_replace_heads_then_load_state_dict",
        }
    raise ModelDeploymentError(f"Unsupported model task: {task_ref}")


def _preprocessing_contract(
    task_ref: str,
    *,
    architecture: str,
    backend_ref: str,
    image_size: int,
) -> dict[str, object]:
    common = {
        "decoded_color_space": "RGB",
        "input_value_source": "uint8_image",
    }
    if task_ref == "classification.single_label.v1":
        return {
            **common,
            "operations": [
                {
                    "implementation": "torchvision.transforms.Resize",
                    "size_hw": [image_size, image_size],
                    "preserve_aspect_ratio": False,
                    "keyword_arguments": {},
                    "default_semantics_source": "recorded_torchvision_version",
                },
                {
                    "implementation": "torchvision.transforms.ToTensor",
                    "layout": "CHW",
                    "dtype": "float32",
                    "uint8_scale": 1.0 / 255.0,
                },
                {
                    "implementation": "torchvision.transforms.Normalize",
                    "mean": list(IMAGENET_MEAN),
                    "std": list(IMAGENET_STD),
                },
            ],
            "batch_shape": ["N", 3, image_size, image_size],
        }
    if task_ref in {
        "detection.axis_aligned_boxes.v1",
        "segmentation.instance_masks.v1",
    }:
        if backend_ref == ULTRALYTICS_BACKEND_REF:
            transform = (
                {
                    "implementation": "screph.rtdetr.scale_fill.v1",
                    "min_size": image_size,
                    "max_size": image_size,
                    "preserve_aspect_ratio": False,
                    "mean": [0.0, 0.0, 0.0],
                    "std": [1.0, 1.0, 1.0],
                    "postprocess_outputs_to_source_image_pixels": True,
                }
                if architecture == "rtdetr-l"
                else {
                    "implementation": "screph.yolo.letterbox.v1",
                    "min_size": image_size,
                    "max_size": image_size,
                    "preserve_aspect_ratio": True,
                    "mean": [0.0, 0.0, 0.0],
                    "std": [1.0, 1.0, 1.0],
                    "size_divisible": 32,
                    "postprocess_outputs_to_source_image_pixels": True,
                }
            )
            return {
                **common,
                "external_operations": [
                    {
                        "implementation": "torch.from_numpy_rgb",
                        "layout": "CHW",
                        "dtype_after_conversion": "float32",
                        "uint8_scale": 1.0 / 255.0,
                    }
                ],
                "model_internal_transform": transform,
            }
        if backend_ref != TORCHVISION_BACKEND_REF:
            raise ModelDeploymentError(f"Unsupported training backend: {backend_ref}")
        if architecture == "ssdlite320_mobilenet_v3_large":
            return {
                **common,
                "external_operations": [
                    {
                        "implementation": "torchvision.transforms.functional.pil_to_tensor",
                        "layout": "CHW",
                        "dtype_after_conversion": "float32",
                        "uint8_scale": 1.0 / 255.0,
                    }
                ],
                "model_internal_transform": {
                    "implementation": (
                        "torchvision.models.detection."
                        "GeneralizedRCNNTransform.fixed_size"
                    ),
                    "min_size": 320,
                    "max_size": 320,
                    "preserve_aspect_ratio": False,
                    "mean": [0.5, 0.5, 0.5],
                    "std": [0.5, 0.5, 0.5],
                    "postprocess_outputs_to_source_image_pixels": True,
                },
            }
        return {
            **common,
            "external_operations": [
                {
                    "implementation": "torchvision.transforms.functional.pil_to_tensor",
                    "layout": "CHW",
                    "dtype_after_conversion": "float32",
                    "uint8_scale": 1.0 / 255.0,
                }
            ],
            "model_internal_transform": {
                "implementation": "torchvision.models.detection.GeneralizedRCNNTransform",
                "min_size": image_size,
                "max_size": image_size,
                "preserve_aspect_ratio": True,
                "mean": list(IMAGENET_MEAN),
                "std": list(IMAGENET_STD),
                "size_divisible": 32,
                "postprocess_outputs_to_source_image_pixels": True,
            },
        }
    raise ModelDeploymentError(f"Unsupported model task: {task_ref}")


def _output_contract(
    task_ref: str,
    *,
    class_count: int,
    confidence_threshold: float,
) -> dict[str, object]:
    if task_ref == "classification.single_label.v1":
        return {
            "kind": "ranked_single_label_classification",
            "top_k": min(3, class_count),
            "prediction_fields": {
                "rank": "one_based_integer",
                "class_id": "string",
                "class_name": "string",
                "confidence": "float_0_to_1",
                "visible": "boolean",
            },
            "class_mapping": "logit_index_maps_directly_to_classes_list_index",
            "visibility_policy": {
                "confidence_greater_than_or_equal": confidence_threshold,
            },
        }
    instance_fields: dict[str, object] = {
        "class_id": "string",
        "class_name": "string",
        "confidence": "float_0_to_1",
        "bbox": {
            "format": "xywh",
            "units": "source_image_pixels",
            "origin": "top_left",
        },
    }
    if task_ref == "segmentation.instance_masks.v1":
        instance_fields["mask"] = {
            "format": "screph.binary-instance-mask.lsb-row-major.v1",
            "encoding": "zlib+base64",
            "origin_fields": ["origin_x", "origin_y"],
            "units": "source_image_pixels",
            "probability_threshold": 0.5,
        }
    if task_ref in {
        "detection.axis_aligned_boxes.v1",
        "segmentation.instance_masks.v1",
    }:
        return {
            "kind": (
                "axis_aligned_detections"
                if task_ref == "detection.axis_aligned_boxes.v1"
                else "instance_masks"
            ),
            "prediction_fields": instance_fields,
            "class_mapping": {
                "background_model_label": 0,
                "classes_list_index": "model_label_minus_one",
            },
            "emission_policy": {
                "confidence_greater_than_or_equal": max(
                    MINIMUM_DETECTION_SCORE,
                    confidence_threshold,
                ),
            },
        }
    raise ModelDeploymentError(f"Unsupported model task: {task_ref}")


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _prune_unreferenced_model_objects(
    objects_root: Path,
    selected_tokens: set[str],
) -> None:
    for child in objects_root.iterdir():
        if child.name in selected_tokens:
            continue
        if (
            _OBJECT_TOKEN.fullmatch(child.name) is None
            or child.is_symlink()
            or not child.is_dir()
        ):
            raise ModelDeploymentError(
                f"Unexpected entry in model deployment object store: {child.name}"
            )
        shutil.rmtree(child)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_temp = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    temporary = Path(raw_temp)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


__all__ = [
    "MODEL_DEPLOYMENT_FORMAT",
    "MODEL_DEPLOYMENT_SCHEMA_RESOURCE",
    "MODEL_DEPLOYMENT_INDEX_FORMAT",
    "MODEL_DEPLOYMENT_INDEX_SCHEMA_RESOURCE",
    "MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE",
    "MaterializedModelDeployment",
    "MaterializedModelDeploymentIndex",
    "PreparedModelDeploymentInputs",
    "ModelDeploymentError",
    "inspect_active_model_deployments",
    "prepare_model_deployment_inputs",
    "materialize_active_model_deployments",
    "materialize_model_deployment_object",
]
