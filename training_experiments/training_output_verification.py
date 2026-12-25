"""Semantic terminal-output verification shared by workers and publishers."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import math
import os
from pathlib import Path

from project_core import (
    ArtifactReader,
    CanonicalJsonError,
    canonical_json_bytes,
    parse_canonical_json_bytes,
    validate_sha256_digest,
)
from training_experiments.model_checkpoint_contract import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    SEGMENTATION_TASK_REF,
    checkpoint_format_for,
)

TRAINING_OUTPUT_VERIFICATION_FORMAT = "screph.training-output-verification.v1"
TRAINING_OUTPUT_VERIFICATION_NAME = "output-verification.json"


class TrainingOutputVerificationError(RuntimeError):
    pass


def write_training_output_verification(
    *,
    torch_module,
    spec: Mapping[str, object],
    checkpoint_path: str | Path,
    metrics_path: str | Path,
    task_ref: str,
    backend_ref: str,
    backend_version: str,
    expected_state_dict: Mapping[str, object],
    training_sample_count: int,
    validation_sample_count: int,
) -> Path:
    """Reload worker outputs and atomically publish their semantic receipt."""

    checkpoint = Path(checkpoint_path).resolve(strict=True)
    metrics = Path(metrics_path).resolve(strict=True)
    output_dir = checkpoint.parent
    if (
        checkpoint.name != "best-model.pt"
        or metrics != output_dir / "metrics.json"
        or not output_dir.is_dir()
    ):
        raise TrainingOutputVerificationError(
            "Training outputs do not use the canonical run-directory layout"
        )
    identity = _identity_from_spec(
        spec,
        task_ref=task_ref,
        backend_ref=backend_ref,
        backend_version=backend_version,
    )
    try:
        checkpoint_payload = torch_module.load(
            checkpoint,
            map_location="cpu",
            weights_only=True,
        )
    except Exception as error:
        raise TrainingOutputVerificationError(
            "Training checkpoint cannot be reloaded safely"
        ) from error
    state_signature = _validate_checkpoint_payload(
        checkpoint_payload,
        identity=identity,
        expected_state_dict=expected_state_dict,
        torch_module=torch_module,
    )
    metrics_payload = _read_metrics(metrics)
    _validate_metrics_payload(
        metrics_payload,
        identity=identity,
        training_sample_count=training_sample_count,
        validation_sample_count=validation_sample_count,
    )
    document = {
        "format": TRAINING_OUTPUT_VERIFICATION_FORMAT,
        **identity,
        "checkpoint_file": checkpoint.name,
        "checkpoint_sha256": _sha256_file(checkpoint),
        "checkpoint_format": checkpoint_format_for(task_ref, backend_ref),
        "metrics_file": metrics.name,
        "metrics_sha256": _sha256_file(metrics),
        "training_sample_count": training_sample_count,
        "validation_sample_count": validation_sample_count,
        "state_dict_key_count": len(expected_state_dict),
        "state_dict_signature_sha256": state_signature,
        "verification": {
            "kind": "managed-worker-post-write-reload",
            "weights_only": True,
            "state_dict_structure": "exact",
        },
    }
    destination = output_dir / TRAINING_OUTPUT_VERIFICATION_NAME
    temporary = output_dir / f"{TRAINING_OUTPUT_VERIFICATION_NAME}.tmp"
    temporary.write_bytes(canonical_json_bytes(document))
    os.replace(temporary, destination)
    return destination.resolve(strict=True)


def load_training_output_verification(
    *,
    work_dir: str | Path,
    task_ref: str,
    backend_ref: str,
    backend_version: str,
    architecture: str,
    class_ids: tuple[str, ...],
    class_names: tuple[str, ...],
    image_size: int,
    experiment_spec_ref: str,
    experiment_spec_digest: str,
    training_sample_count: int,
    validation_sample_count: int,
) -> dict[str, object]:
    """Validate a worker receipt against its exact terminal files and request."""

    try:
        root = Path(work_dir).resolve(strict=True)
        checkpoint = (root / "best-model.pt").resolve(strict=True)
        metrics_path = (root / "metrics.json").resolve(strict=True)
        receipt_path = (root / TRAINING_OUTPUT_VERIFICATION_NAME).resolve(strict=True)
        document = parse_canonical_json_bytes(receipt_path.read_bytes())
    except (OSError, RuntimeError, CanonicalJsonError) as error:
        raise TrainingOutputVerificationError(
            "Training output verification receipt is unreadable"
        ) from error
    identity = {
        "task_ref": task_ref,
        "backend_ref": backend_ref,
        "backend_version": backend_version,
        "architecture": architecture,
        "class_ids": list(class_ids),
        "class_names": list(class_names),
        "image_size": image_size,
        "experiment_spec_ref": experiment_spec_ref,
        "experiment_spec_digest": experiment_spec_digest,
    }
    metrics_payload = _read_metrics(metrics_path)
    _validate_receipt_document(
        document,
        identity=identity,
        checkpoint_digest=_sha256_file(checkpoint),
        metrics_digest=_sha256_file(metrics_path),
        training_sample_count=training_sample_count,
        validation_sample_count=validation_sample_count,
        metrics_payload=metrics_payload,
    )
    return dict(document)


def require_candidate_output_verification(
    artifacts: ArtifactReader,
    candidate: Mapping[str, object],
) -> dict[str, object]:
    """Require a receipt bound to the exact immutable candidate dependencies."""

    receipt = candidate.get("output_verification")
    recipe = candidate.get("recipe")
    class_ids = candidate.get("class_ids")
    class_names = candidate.get("class_names")
    if (
        not isinstance(receipt, Mapping)
        or not isinstance(recipe, Mapping)
        or not isinstance(class_ids, list)
        or not isinstance(class_names, list)
    ):
        raise TrainingOutputVerificationError(
            "Candidate output verification is incomplete"
        )
    try:
        checkpoint_ref = str(candidate.get("checkpoint_ref") or "")
        metrics_ref = str(candidate.get("metrics_ref") or "")
        checkpoint_digest = validate_sha256_digest(
            str(candidate.get("checkpoint_digest") or "")
        )
        metrics_digest = validate_sha256_digest(
            str(candidate.get("metrics_digest") or "")
        )
        if artifacts.current_digest(checkpoint_ref) != checkpoint_digest:
            raise TrainingOutputVerificationError(
                "Candidate checkpoint digest changed"
            )
        if artifacts.current_digest(metrics_ref) != metrics_digest:
            raise TrainingOutputVerificationError("Candidate metrics digest changed")
        identity = {
            "task_ref": str(candidate.get("task_ref") or ""),
            "backend_ref": str(candidate.get("backend_ref") or ""),
            "backend_version": str(candidate.get("backend_version") or ""),
            "architecture": str(candidate.get("architecture") or ""),
            "class_ids": list(class_ids),
            "class_names": list(class_names),
            "image_size": _positive_int(recipe.get("image_size"), "image_size"),
            "experiment_spec_ref": str(candidate.get("experiment_spec_ref") or ""),
            "experiment_spec_digest": str(
                candidate.get("experiment_spec_digest") or ""
            ),
        }
        metrics_payload = artifacts.load_json(metrics_ref)
    except TrainingOutputVerificationError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        raise TrainingOutputVerificationError(
            "Candidate output verification dependencies are invalid"
        ) from error
    training_sample_count = _positive_int(
        receipt.get("training_sample_count"), "training_sample_count"
    )
    validation_sample_count = _positive_int(
        receipt.get("validation_sample_count"), "validation_sample_count"
    )
    if not isinstance(metrics_payload, Mapping):
        raise TrainingOutputVerificationError("Candidate metrics are not an object")
    _validate_receipt_document(
        receipt,
        identity=identity,
        checkpoint_digest=checkpoint_digest,
        metrics_digest=metrics_digest,
        training_sample_count=training_sample_count,
        validation_sample_count=validation_sample_count,
        metrics_payload=metrics_payload,
    )
    return dict(receipt)


def _identity_from_spec(
    spec: Mapping[str, object],
    *,
    task_ref: str,
    backend_ref: str,
    backend_version: str,
) -> dict[str, object]:
    class_ids = spec.get("class_ids")
    class_names = spec.get("class_names")
    if (
        not isinstance(class_ids, list)
        or not isinstance(class_names, list)
        or not class_ids
        or len(class_ids) != len(class_names)
        or any(type(item) is not str or not item for item in (*class_ids, *class_names))
    ):
        raise TrainingOutputVerificationError("Training class mapping is invalid")
    identity = {
        "task_ref": task_ref,
        "backend_ref": backend_ref,
        "backend_version": backend_version,
        "architecture": str(spec.get("architecture") or ""),
        "class_ids": list(class_ids),
        "class_names": list(class_names),
        "image_size": int(spec.get("image_size") or 0),
        "experiment_spec_ref": str(spec.get("experiment_spec_ref") or ""),
        "experiment_spec_digest": str(spec.get("experiment_spec_digest") or ""),
    }
    if not all(
        identity[field]
        for field in (
            "task_ref",
            "backend_ref",
            "backend_version",
            "architecture",
            "experiment_spec_ref",
            "experiment_spec_digest",
        )
    ) or int(identity["image_size"]) < 1:
        raise TrainingOutputVerificationError("Training output identity is incomplete")
    try:
        validate_sha256_digest(str(identity["experiment_spec_digest"]))
        checkpoint_format_for(task_ref, backend_ref)
    except ValueError as error:
        raise TrainingOutputVerificationError(
            "Training output identity is invalid"
        ) from error
    return identity


def _validate_checkpoint_payload(
    payload: object,
    *,
    identity: Mapping[str, object],
    expected_state_dict: Mapping[str, object],
    torch_module,
) -> str:
    if not isinstance(payload, Mapping):
        raise TrainingOutputVerificationError("Training checkpoint is not an object")
    expected_format = checkpoint_format_for(
        str(identity["task_ref"]), str(identity["backend_ref"])
    )
    for field in (
        "backend_ref",
        "backend_version",
        "architecture",
        "class_ids",
        "class_names",
        "image_size",
        "experiment_spec_ref",
        "experiment_spec_digest",
    ):
        if payload.get(field) != identity[field]:
            raise TrainingOutputVerificationError(
                f"Training checkpoint has mismatched {field}"
            )
    if payload.get("format") != expected_format:
        raise TrainingOutputVerificationError("Training checkpoint format is invalid")
    state_dict = payload.get("state_dict")
    if not isinstance(state_dict, Mapping) or not state_dict:
        raise TrainingOutputVerificationError("Training checkpoint state_dict is empty")
    actual_signature = _state_dict_signature(state_dict, torch_module=torch_module)
    expected_signature = _state_dict_signature(
        expected_state_dict, torch_module=torch_module
    )
    if actual_signature != expected_signature:
        raise TrainingOutputVerificationError(
            "Training checkpoint state_dict differs from the selected model"
        )
    return "sha256:" + hashlib.sha256(
        canonical_json_bytes(actual_signature)
    ).hexdigest()


def _state_dict_signature(state_dict: Mapping[str, object], *, torch_module) -> list:
    if not state_dict:
        raise TrainingOutputVerificationError("Expected state_dict is empty")
    signature = []
    for key in sorted(state_dict):
        value = state_dict[key]
        if type(key) is not str or not key or not torch_module.is_tensor(value):
            raise TrainingOutputVerificationError(
                "Training state_dict contains a non-tensor entry"
            )
        if (value.is_floating_point() or value.is_complex()) and not bool(
            torch_module.isfinite(value).all().item()
        ):
            raise TrainingOutputVerificationError(
                f"Training state_dict contains non-finite values: {key}"
            )
        signature.append(
            {
                "key": key,
                "shape": [int(dimension) for dimension in value.shape],
                "dtype": str(value.dtype),
            }
        )
    return signature


def _validate_receipt_document(
    document: object,
    *,
    identity: Mapping[str, object],
    checkpoint_digest: str,
    metrics_digest: str,
    training_sample_count: int,
    validation_sample_count: int,
    metrics_payload: Mapping[str, object],
) -> None:
    if not isinstance(document, Mapping):
        raise TrainingOutputVerificationError(
            "Training output verification receipt is not an object"
        )
    expected_fields = {
        "format",
        "task_ref",
        "backend_ref",
        "backend_version",
        "architecture",
        "class_ids",
        "class_names",
        "image_size",
        "experiment_spec_ref",
        "experiment_spec_digest",
        "checkpoint_file",
        "checkpoint_sha256",
        "checkpoint_format",
        "metrics_file",
        "metrics_sha256",
        "training_sample_count",
        "validation_sample_count",
        "state_dict_key_count",
        "state_dict_signature_sha256",
        "verification",
    }
    if set(document) != expected_fields:
        raise TrainingOutputVerificationError(
            "Training output verification receipt fields differ"
        )
    if document.get("format") != TRAINING_OUTPUT_VERIFICATION_FORMAT:
        raise TrainingOutputVerificationError(
            "Training output verification format is unsupported"
        )
    for field, expected in identity.items():
        if document.get(field) != expected:
            raise TrainingOutputVerificationError(
                f"Training output verification has mismatched {field}"
            )
    if (
        document.get("checkpoint_file") != "best-model.pt"
        or document.get("metrics_file") != "metrics.json"
        or document.get("checkpoint_sha256") != checkpoint_digest
        or document.get("metrics_sha256") != metrics_digest
        or document.get("checkpoint_format")
        != checkpoint_format_for(
            str(identity["task_ref"]), str(identity["backend_ref"])
        )
        or document.get("training_sample_count") != training_sample_count
        or document.get("validation_sample_count") != validation_sample_count
        or _positive_int(document.get("state_dict_key_count"), "state_dict_key_count")
        < 1
    ):
        raise TrainingOutputVerificationError(
            "Training output verification does not match terminal artifacts"
        )
    try:
        validate_sha256_digest(
            str(document.get("state_dict_signature_sha256") or "")
        )
    except ValueError as error:
        raise TrainingOutputVerificationError(
            "Training output state-dict signature is invalid"
        ) from error
    verification = document.get("verification")
    if verification != {
        "kind": "managed-worker-post-write-reload",
        "weights_only": True,
        "state_dict_structure": "exact",
    }:
        raise TrainingOutputVerificationError(
            "Training output verification method is invalid"
        )
    _validate_metrics_payload(
        metrics_payload,
        identity=identity,
        training_sample_count=training_sample_count,
        validation_sample_count=validation_sample_count,
    )


def _validate_metrics_payload(
    metrics: Mapping[str, object],
    *,
    identity: Mapping[str, object],
    training_sample_count: int,
    validation_sample_count: int,
) -> None:
    _positive_int(training_sample_count, "training_sample_count")
    _positive_int(validation_sample_count, "validation_sample_count")
    if (
        metrics.get("task_ref") != identity["task_ref"]
        or metrics.get("backend_ref") != identity["backend_ref"]
        or metrics.get("backend_version") != identity["backend_version"]
        or metrics.get("class_names") != identity["class_names"]
        or _positive_int(metrics.get("training_sample_count"), "training_sample_count")
        != training_sample_count
        or _positive_int(metrics.get("validation_sample_count"), "validation_sample_count")
        != validation_sample_count
        or _positive_int(metrics.get("epoch"), "epoch") < 1
        or not isinstance(metrics.get("errors"), list)
    ):
        raise TrainingOutputVerificationError(
            "Training metrics do not match the immutable run identity"
        )
    task_ref = str(identity["task_ref"])
    required_metrics = {
        CLASSIFICATION_TASK_REF: (
            "accuracy",
            "macro_f1",
            "train_loss",
            "validation_loss",
        ),
        DETECTION_TASK_REF: ("map50", "map50_95", "precision", "recall", "train_loss"),
        SEGMENTATION_TASK_REF: (
            "mask_map50",
            "mask_map50_95",
            "mask_precision",
            "mask_recall",
            "train_loss",
        ),
    }[task_ref]
    for field in required_metrics:
        value = metrics.get(field)
        if type(value) not in {int, float} or not math.isfinite(float(value)):
            raise TrainingOutputVerificationError(
                f"Training metrics are missing finite {field}"
            )
        if float(value) < 0.0:
            raise TrainingOutputVerificationError(
                f"Training metric {field} cannot be negative"
            )
        if not field.endswith("loss") and float(value) > 1.0:
            raise TrainingOutputVerificationError(
                f"Training metric {field} cannot exceed 1"
            )


def _read_metrics(path: Path) -> dict[str, object]:
    try:
        payload = parse_canonical_json_bytes(path.read_bytes())
    except (OSError, CanonicalJsonError) as error:
        raise TrainingOutputVerificationError("Training metrics are unreadable") from error
    if not isinstance(payload, dict):
        raise TrainingOutputVerificationError("Training metrics are not an object")
    return payload


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value < 1:
        raise TrainingOutputVerificationError(f"{field} must be a positive integer")
    return value


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


__all__ = [
    "TRAINING_OUTPUT_VERIFICATION_FORMAT",
    "TRAINING_OUTPUT_VERIFICATION_NAME",
    "TrainingOutputVerificationError",
    "load_training_output_verification",
    "require_candidate_output_verification",
    "write_training_output_verification",
]
