"""Project-owned description of how a promoted model serves the final program."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import re
from pathlib import Path

from project_core import (
    ArtifactReader,
    ArtifactStore,
    AtomicStoreConflictError,
    validate_sha256_digest,
)
from schemas.contract_validation import contract_schema_errors

MODEL_APPLICATION_PROFILE_FORMAT = "screph.model-application-profile.v1"
MODEL_APPLICATION_PROFILE_SCHEMA_RESOURCE = (
    "screph-model-application-profile-1.0.0.schema.json"
)
_MODEL_ID = re.compile(r"^model:([0-9a-f]{32})$")
_SUPPORTED_TASKS = {
    "classification.single_label.v1",
    "detection.axis_aligned_boxes.v1",
    "segmentation.instance_masks.v1",
}


class ModelApplicationProfileError(RuntimeError):
    pass


def _text(value: object, name: str, *, maximum: int, required: bool = False) -> str:
    if type(value) is not str:
        raise TypeError(f"{name} must be a string")
    normalized = value.strip()
    if required and not normalized:
        raise ValueError(f"{name} is required")
    if len(normalized) > maximum:
        raise ValueError(f"{name} must contain at most {maximum} characters")
    return normalized


@dataclass(frozen=True, slots=True)
class ModelApplicationProfileValues:
    """Human intent kept separate from model weights and training evidence."""

    include_in_final_program: bool
    model_description: str
    program_role: str
    input_source: str
    output_usage: str
    uncertainty_policy: str = ""
    execution_constraints: str = ""
    agent_notes: str = ""

    def __post_init__(self) -> None:
        if type(self.include_in_final_program) is not bool:
            raise TypeError("include_in_final_program must be a boolean")
        for field_name, maximum, required in (
            ("model_description", 4000, False),
            ("program_role", 4000, False),
            ("input_source", 4000, self.include_in_final_program),
            ("output_usage", 4000, self.include_in_final_program),
            ("uncertainty_policy", 4000, False),
            ("execution_constraints", 4000, False),
            ("agent_notes", 8000, False),
        ):
            object.__setattr__(
                self,
                field_name,
                _text(
                    getattr(self, field_name),
                    field_name,
                    maximum=maximum,
                    required=required,
                ),
            )


@dataclass(frozen=True, slots=True)
class ModelApplicationProfile:
    model_id: str
    task_ref: str
    model_manifest_ref: str
    model_manifest_digest: str
    revision: int
    previous_profile_digest: str | None
    values: ModelApplicationProfileValues
    updated_by_actor_ref: str
    updated_at: str
    artifact_ref: str
    artifact_digest: str

    def to_document(self) -> dict[str, object]:
        return {
            "format": MODEL_APPLICATION_PROFILE_FORMAT,
            "model_id": self.model_id,
            "task_ref": self.task_ref,
            "model_manifest_ref": self.model_manifest_ref,
            "model_manifest_digest": self.model_manifest_digest,
            "revision": self.revision,
            "previous_profile_digest": self.previous_profile_digest,
            "include_in_final_program": self.values.include_in_final_program,
            "model_description": self.values.model_description,
            "program_role": self.values.program_role,
            "input_source": self.values.input_source,
            "output_usage": self.values.output_usage,
            "uncertainty_policy": self.values.uncertainty_policy,
            "execution_constraints": self.values.execution_constraints,
            "agent_notes": self.values.agent_notes,
            "updated_by_actor_ref": self.updated_by_actor_ref,
            "updated_at": self.updated_at,
        }


def model_application_profile_ref(model_id: str) -> str:
    match = _MODEL_ID.fullmatch(str(model_id or ""))
    if match is None:
        raise ValueError("model_id must contain a Screph model UUID token")
    return f"models/application-profiles/{match.group(1)}.json"


def suggested_model_application_values(
    *,
    task_ref: str,
    model_description: str,
) -> ModelApplicationProfileValues:
    if task_ref not in _SUPPORTED_TASKS:
        raise ValueError(f"Unsupported image-model task: {task_ref}")
    return ModelApplicationProfileValues(
        include_in_final_program=False,
        model_description=_text(
            model_description,
            "model_description",
            maximum=4000,
            required=False,
        ),
        program_role="",
        input_source="",
        output_usage="",
    )


def create_model_application_profile(
    *,
    artifact_root: str | Path,
    model_id: str,
    task_ref: str,
    model_manifest_ref: str,
    model_manifest_digest: str,
    values: ModelApplicationProfileValues,
    actor_ref: str = "actor:human:local",
) -> ModelApplicationProfile:
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    artifact_ref = model_application_profile_ref(model_id)
    if artifacts.current_digest(artifact_ref) is not None:
        raise ModelApplicationProfileError("Model application profile already exists")
    _verify_model_identity(
        artifacts,
        model_id=model_id,
        task_ref=task_ref,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=model_manifest_digest,
    )
    profile = _profile(
        model_id=model_id,
        task_ref=task_ref,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=model_manifest_digest,
        revision=1,
        previous_profile_digest=None,
        values=values,
        actor_ref=actor_ref,
        artifact_ref=artifact_ref,
        artifact_digest="sha256:" + "0" * 64,
    )
    record = artifacts.write_json(
        artifact_ref,
        _validated_profile_document(profile),
        producer="training_experiments.model_application",
    )
    return _from_document(
        profile.to_document(),
        artifact_ref=artifact_ref,
        artifact_digest=record.content_sha256,
    )


def update_model_application_profile(
    *,
    artifact_root: str | Path,
    current: ModelApplicationProfile,
    values: ModelApplicationProfileValues,
    actor_ref: str = "actor:human:local",
) -> ModelApplicationProfile:
    if not isinstance(current, ModelApplicationProfile):
        raise TypeError("current must be a ModelApplicationProfile")
    if not isinstance(values, ModelApplicationProfileValues):
        raise TypeError("values must be ModelApplicationProfileValues")
    if values == current.values:
        return current
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    if artifacts.current_digest(current.artifact_ref) != current.artifact_digest:
        raise ModelApplicationProfileError(
            "Model application profile changed while it was being edited"
        )
    _verify_model_identity(
        artifacts,
        model_id=current.model_id,
        task_ref=current.task_ref,
        model_manifest_ref=current.model_manifest_ref,
        model_manifest_digest=current.model_manifest_digest,
    )
    replacement = _profile(
        model_id=current.model_id,
        task_ref=current.task_ref,
        model_manifest_ref=current.model_manifest_ref,
        model_manifest_digest=current.model_manifest_digest,
        revision=current.revision + 1,
        previous_profile_digest=current.artifact_digest,
        values=values,
        actor_ref=actor_ref,
        artifact_ref=current.artifact_ref,
        artifact_digest="sha256:" + "0" * 64,
    )
    try:
        record = artifacts.replace_json(
            current.artifact_ref,
            _validated_profile_document(replacement),
            expected_current_digest=current.artifact_digest,
            producer="training_experiments.model_application",
        )
    except AtomicStoreConflictError as error:
        raise ModelApplicationProfileError(
            "Model application profile changed while it was being edited"
        ) from error
    return _from_document(
        replacement.to_document(),
        artifact_ref=current.artifact_ref,
        artifact_digest=record.content_sha256,
    )


def load_model_application_profile(
    *,
    artifact_root: str | Path,
    model_id: str,
    task_ref: str,
    model_manifest_ref: str,
    model_manifest_digest: str,
) -> ModelApplicationProfile | None:
    artifacts = ArtifactReader(Path(artifact_root).resolve(strict=True))
    artifact_ref = model_application_profile_ref(model_id)
    artifact_digest = artifacts.current_digest(artifact_ref)
    if artifact_digest is None:
        return None
    _verify_model_identity(
        artifacts,
        model_id=model_id,
        task_ref=task_ref,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=model_manifest_digest,
    )
    document = artifacts.load_json(artifact_ref)
    errors = contract_schema_errors(
        MODEL_APPLICATION_PROFILE_SCHEMA_RESOURCE,
        document,
    )
    if errors:
        raise ModelApplicationProfileError(
            "Model application profile contract is invalid: " + "; ".join(errors)
        )
    profile = _from_document(
        document,
        artifact_ref=artifact_ref,
        artifact_digest=artifact_digest,
    )
    if (
        profile.model_id != model_id
        or profile.task_ref != task_ref
        or profile.model_manifest_ref != model_manifest_ref
        or profile.model_manifest_digest != model_manifest_digest
    ):
        raise ModelApplicationProfileError(
            "Model application profile belongs to another promoted model"
        )
    return profile


def _verify_model_identity(
    artifacts: ArtifactReader,
    *,
    model_id: str,
    task_ref: str,
    model_manifest_ref: str,
    model_manifest_digest: str,
) -> None:
    from .model_promotion import PROMOTED_MODEL_FORMAT

    model_application_profile_ref(model_id)
    if task_ref not in _SUPPORTED_TASKS:
        raise ValueError(f"Unsupported image-model task: {task_ref}")
    expected_digest = validate_sha256_digest(model_manifest_digest)
    if artifacts.current_digest(model_manifest_ref) != expected_digest:
        raise ModelApplicationProfileError("Promoted model manifest digest changed")
    manifest = artifacts.load_json(model_manifest_ref)
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != PROMOTED_MODEL_FORMAT
        or manifest.get("model_id") != model_id
        or manifest.get("task_ref") != task_ref
    ):
        raise ModelApplicationProfileError("Promoted model identity is invalid")


def _validated_profile_document(
    profile: ModelApplicationProfile,
) -> dict[str, object]:
    document = profile.to_document()
    errors = contract_schema_errors(
        MODEL_APPLICATION_PROFILE_SCHEMA_RESOURCE,
        document,
    )
    if errors:
        raise ModelApplicationProfileError(
            "Model application profile contract is invalid: " + "; ".join(errors)
        )
    return document


def _profile(
    *,
    model_id: str,
    task_ref: str,
    model_manifest_ref: str,
    model_manifest_digest: str,
    revision: int,
    previous_profile_digest: str | None,
    values: ModelApplicationProfileValues,
    actor_ref: str,
    artifact_ref: str,
    artifact_digest: str,
) -> ModelApplicationProfile:
    if not isinstance(values, ModelApplicationProfileValues):
        raise TypeError("values must be ModelApplicationProfileValues")
    return ModelApplicationProfile(
        model_id=model_id,
        task_ref=task_ref,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=validate_sha256_digest(model_manifest_digest),
        revision=revision,
        previous_profile_digest=previous_profile_digest,
        values=values,
        updated_by_actor_ref=_text(
            actor_ref,
            "actor_ref",
            maximum=512,
            required=True,
        ),
        updated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        artifact_ref=artifact_ref,
        artifact_digest=artifact_digest,
    )


def _from_document(
    document: object,
    *,
    artifact_ref: str,
    artifact_digest: str,
) -> ModelApplicationProfile:
    if not isinstance(document, dict):
        raise ModelApplicationProfileError("Model application profile must be an object")
    expected = {
        "format",
        "model_id",
        "task_ref",
        "model_manifest_ref",
        "model_manifest_digest",
        "revision",
        "previous_profile_digest",
        "include_in_final_program",
        "model_description",
        "program_role",
        "input_source",
        "output_usage",
        "uncertainty_policy",
        "execution_constraints",
        "agent_notes",
        "updated_by_actor_ref",
        "updated_at",
    }
    if set(document) != expected or document.get("format") != (
        MODEL_APPLICATION_PROFILE_FORMAT
    ):
        raise ModelApplicationProfileError("Model application profile format is invalid")
    revision = document["revision"]
    if type(revision) is not int or revision < 1:
        raise ModelApplicationProfileError("Model application profile revision is invalid")
    previous = document["previous_profile_digest"]
    if revision == 1:
        if previous is not None:
            raise ModelApplicationProfileError("Initial profile cannot have a parent")
    else:
        try:
            previous = validate_sha256_digest(previous)
        except (TypeError, ValueError) as error:
            raise ModelApplicationProfileError(
                "Updated profile must identify its previous revision"
            ) from error
    try:
        values = ModelApplicationProfileValues(
            include_in_final_program=document["include_in_final_program"],
            model_description=document["model_description"],
            program_role=document["program_role"],
            input_source=document["input_source"],
            output_usage=document["output_usage"],
            uncertainty_policy=document["uncertainty_policy"],
            execution_constraints=document["execution_constraints"],
            agent_notes=document["agent_notes"],
        )
        return ModelApplicationProfile(
            model_id=str(document["model_id"]),
            task_ref=str(document["task_ref"]),
            model_manifest_ref=str(document["model_manifest_ref"]),
            model_manifest_digest=validate_sha256_digest(
                document["model_manifest_digest"]
            ),
            revision=revision,
            previous_profile_digest=previous,
            values=values,
            updated_by_actor_ref=_text(
                document["updated_by_actor_ref"],
                "updated_by_actor_ref",
                maximum=512,
                required=True,
            ),
            updated_at=_text(
                document["updated_at"],
                "updated_at",
                maximum=128,
                required=True,
            ),
            artifact_ref=artifact_ref,
            artifact_digest=validate_sha256_digest(artifact_digest),
        )
    except (TypeError, ValueError) as error:
        raise ModelApplicationProfileError(
            "Model application profile fields are invalid"
        ) from error


__all__ = [
    "MODEL_APPLICATION_PROFILE_FORMAT",
    "MODEL_APPLICATION_PROFILE_SCHEMA_RESOURCE",
    "ModelApplicationProfile",
    "ModelApplicationProfileError",
    "ModelApplicationProfileValues",
    "create_model_application_profile",
    "load_model_application_profile",
    "model_application_profile_ref",
    "suggested_model_application_values",
    "update_model_application_profile",
]
