"""Strict Qt-free value contracts for training recipe advice."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import TypeAlias

from project_core import (
    CANONICAL_JSON_PROFILE,
    canonical_json_bytes,
    canonical_json_digest,
    validate_sha256_digest,
)

from ..model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)

TRAINING_DATASET_PROFILE_FORMAT = "screph.training-dataset-profile.v1"
TRAINING_RECIPE_ADVICE_REQUEST_FORMAT = "screph.training-recipe-advice-request.v1"
TRAINING_RECIPE_ADVICE_FORMAT = "screph.training-recipe-advice.v1"

DRAFT_DATASET_CONTEXT = "draft"
FROZEN_DATASET_CONTEXT = "dataset_version"

AUGMENTATION_OFF_REF = "augmentation:off.v1"
AUGMENTATION_STANDARD_REF = "augmentation:standard.v1"
TRAINING_AUGMENTATION_REFS = (
    AUGMENTATION_OFF_REF,
    AUGMENTATION_STANDARD_REF,
)

ADVISABLE_RECIPE_FIELDS = (
    "learning_rate",
    "batch_size",
    "image_size",
    "augmentation_recipe_ref",
)

_TASK_REFS = {
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
}

RecipePatchValue: TypeAlias = str | int | float | bool


class TrainingAutotuningContractError(ValueError):
    """Raised when an autotuning DTO violates its exact contract."""


@dataclass(frozen=True, slots=True)
class TrainingDatasetIdentity:
    """Exact draft or frozen-version identity used by a dataset profile."""

    context_kind: str
    dataset_id: str
    draft_revision: int = 0
    dataset_version_ref: str = ""
    dataset_version_digest: str = ""
    training_view_ref: str = ""
    training_view_digest: str = ""
    split_ref: str = ""
    split_digest: str = ""

    def __post_init__(self) -> None:
        _require_text(self.context_kind, "context_kind")
        _require_text(self.dataset_id, "dataset_id")
        if self.context_kind == DRAFT_DATASET_CONTEXT:
            if type(self.draft_revision) is not int or self.draft_revision < 1:
                raise TrainingAutotuningContractError(
                    "Draft dataset identity requires a positive revision"
                )
            if any(
                (
                    self.dataset_version_ref,
                    self.dataset_version_digest,
                    self.training_view_ref,
                    self.training_view_digest,
                    self.split_ref,
                    self.split_digest,
                )
            ):
                raise TrainingAutotuningContractError(
                    "Draft dataset identity cannot contain frozen refs"
                )
            return
        if self.context_kind != FROZEN_DATASET_CONTEXT:
            raise TrainingAutotuningContractError(
                f"Unsupported dataset context kind: {self.context_kind!r}"
            )
        if self.draft_revision != 0:
            raise TrainingAutotuningContractError(
                "Frozen dataset identity cannot contain draft_revision"
            )
        for field_name in (
            "dataset_version_ref",
            "training_view_ref",
            "split_ref",
        ):
            _require_text(getattr(self, field_name), field_name)
        for field_name in (
            "dataset_version_digest",
            "training_view_digest",
            "split_digest",
        ):
            _require_digest(getattr(self, field_name), field_name)

    def to_document(self) -> dict[str, object]:
        if self.context_kind == DRAFT_DATASET_CONTEXT:
            return {
                "context_kind": self.context_kind,
                "dataset_id": self.dataset_id,
                "draft_revision": self.draft_revision,
            }
        return {
            "context_kind": self.context_kind,
            "dataset_id": self.dataset_id,
            "dataset_version_ref": self.dataset_version_ref,
            "dataset_version_digest": self.dataset_version_digest,
            "training_view_ref": self.training_view_ref,
            "training_view_digest": self.training_view_digest,
            "split_ref": self.split_ref,
            "split_digest": self.split_digest,
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingDatasetIdentity":
        value = _require_mapping(document, "dataset_identity")
        kind = _required_text_field(value, "context_kind")
        if kind == DRAFT_DATASET_CONTEXT:
            _require_exact_fields(
                value,
                {"context_kind", "dataset_id", "draft_revision"},
                "draft dataset identity",
            )
            return cls(
                context_kind=kind,
                dataset_id=_required_text_field(value, "dataset_id"),
                draft_revision=_required_int_field(value, "draft_revision"),
            )
        if kind == FROZEN_DATASET_CONTEXT:
            _require_exact_fields(
                value,
                {
                    "context_kind",
                    "dataset_id",
                    "dataset_version_ref",
                    "dataset_version_digest",
                    "training_view_ref",
                    "training_view_digest",
                    "split_ref",
                    "split_digest",
                },
                "frozen dataset identity",
            )
            return cls(
                context_kind=kind,
                dataset_id=_required_text_field(value, "dataset_id"),
                dataset_version_ref=_required_text_field(value, "dataset_version_ref"),
                dataset_version_digest=_required_text_field(
                    value, "dataset_version_digest"
                ),
                training_view_ref=_required_text_field(value, "training_view_ref"),
                training_view_digest=_required_text_field(
                    value, "training_view_digest"
                ),
                split_ref=_required_text_field(value, "split_ref"),
                split_digest=_required_text_field(value, "split_digest"),
            )
        raise TrainingAutotuningContractError(
            f"Unsupported dataset context kind: {kind!r}"
        )

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


@dataclass(frozen=True, slots=True)
class QuantileSummary:
    minimum: float
    p25: float
    median: float
    p75: float
    maximum: float

    def __post_init__(self) -> None:
        values = (
            self.minimum,
            self.p25,
            self.median,
            self.p75,
            self.maximum,
        )
        if any(
            type(value) is not float or not math.isfinite(value) for value in values
        ):
            raise TrainingAutotuningContractError(
                "Quantile values must be finite floats"
            )
        if any(value < 0.0 for value in values) or tuple(sorted(values)) != values:
            raise TrainingAutotuningContractError(
                "Quantile values must be non-negative and ordered"
            )

    def to_document(self) -> dict[str, float]:
        return {
            "minimum": self.minimum,
            "p25": self.p25,
            "median": self.median,
            "p75": self.p75,
            "maximum": self.maximum,
        }

    @classmethod
    def from_document(cls, document: object) -> "QuantileSummary":
        value = _require_mapping(document, "quantile summary")
        _require_exact_fields(
            value,
            {"minimum", "p25", "median", "p75", "maximum"},
            "quantile summary",
        )
        return cls(
            minimum=_required_float_field(value, "minimum"),
            p25=_required_float_field(value, "p25"),
            median=_required_float_field(value, "median"),
            p75=_required_float_field(value, "p75"),
            maximum=_required_float_field(value, "maximum"),
        )


@dataclass(frozen=True, slots=True)
class TrainingClassCount:
    class_id: str
    train_count: int
    validation_count: int

    def __post_init__(self) -> None:
        _require_text(self.class_id, "class_id")
        for field_name in ("train_count", "validation_count"):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise TrainingAutotuningContractError(
                    f"{field_name} must be a non-negative int"
                )

    @property
    def total_count(self) -> int:
        return self.train_count + self.validation_count

    def to_document(self) -> dict[str, object]:
        return {
            "class_id": self.class_id,
            "train_count": self.train_count,
            "validation_count": self.validation_count,
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingClassCount":
        value = _require_mapping(document, "class count")
        _require_exact_fields(
            value,
            {"class_id", "train_count", "validation_count"},
            "class count",
        )
        return cls(
            class_id=_required_text_field(value, "class_id"),
            train_count=_required_int_field(value, "train_count"),
            validation_count=_required_int_field(value, "validation_count"),
        )


@dataclass(frozen=True, slots=True)
class TrainingDatasetProfile:
    task_ref: str
    identity: TrainingDatasetIdentity
    train_sample_count: int
    validation_sample_count: int
    train_group_count: int
    validation_group_count: int
    class_counts: tuple[TrainingClassCount, ...]
    class_imbalance_ratio: float | None
    image_width_px: QuantileSummary
    image_height_px: QuantileSummary
    image_aspect_ratio: QuantileSummary
    object_count: int
    instance_count: int
    empty_sample_count: int
    bbox_area_ratio: QuantileSummary | None
    bbox_aspect_ratio: QuantileSummary | None
    mask_area_ratio: QuantileSummary | None
    approximation_flags: tuple[str, ...]
    warnings: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.task_ref not in _TASK_REFS:
            raise TrainingAutotuningContractError(
                f"Unsupported training task: {self.task_ref!r}"
            )
        if not isinstance(self.identity, TrainingDatasetIdentity):
            raise TypeError("identity must be TrainingDatasetIdentity")
        for field_name in (
            "train_sample_count",
            "validation_sample_count",
            "train_group_count",
            "validation_group_count",
            "object_count",
            "instance_count",
            "empty_sample_count",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise TrainingAutotuningContractError(
                    f"{field_name} must be a non-negative int"
                )
        if self.train_sample_count + self.validation_sample_count < 1:
            raise TrainingAutotuningContractError(
                "Dataset profile requires at least one non-test sample"
            )
        if self.empty_sample_count > (
            self.train_sample_count + self.validation_sample_count
        ):
            raise TrainingAutotuningContractError(
                "empty_sample_count exceeds sample count"
            )
        if not self.class_counts or any(
            not isinstance(item, TrainingClassCount) for item in self.class_counts
        ):
            raise TrainingAutotuningContractError("class_counts are required")
        class_ids = tuple(item.class_id for item in self.class_counts)
        if len(class_ids) != len(set(class_ids)):
            raise TrainingAutotuningContractError("class_counts contain duplicates")
        if self.class_imbalance_ratio is not None and (
            type(self.class_imbalance_ratio) is not float
            or not math.isfinite(self.class_imbalance_ratio)
            or self.class_imbalance_ratio < 1.0
        ):
            raise TrainingAutotuningContractError(
                "class_imbalance_ratio must be null or a finite float >= 1"
            )
        for field_name in (
            "image_width_px",
            "image_height_px",
            "image_aspect_ratio",
        ):
            if not isinstance(getattr(self, field_name), QuantileSummary):
                raise TypeError(f"{field_name} must be QuantileSummary")
        for field_name in (
            "bbox_area_ratio",
            "bbox_aspect_ratio",
            "mask_area_ratio",
        ):
            value = getattr(self, field_name)
            if value is not None and not isinstance(value, QuantileSummary):
                raise TypeError(f"{field_name} must be QuantileSummary or None")
        _require_sorted_unique_text(self.approximation_flags, "approximation_flags")
        _require_sorted_unique_text(self.warnings, "warnings")
        self._validate_task_shape()

    def _validate_task_shape(self) -> None:
        class_total = sum(item.total_count for item in self.class_counts)
        sample_total = self.train_sample_count + self.validation_sample_count
        if self.task_ref == CLASSIFICATION_TASK_REF:
            if class_total != sample_total:
                raise TrainingAutotuningContractError(
                    "Classification class counts must equal sample count"
                )
            if any(
                (
                    self.object_count,
                    self.instance_count,
                    self.empty_sample_count,
                )
            ) or any(
                value is not None
                for value in (
                    self.bbox_area_ratio,
                    self.bbox_aspect_ratio,
                    self.mask_area_ratio,
                )
            ):
                raise TrainingAutotuningContractError(
                    "Classification profile cannot contain object evidence"
                )
            return
        if self.task_ref == DETECTION_TASK_REF:
            if class_total != self.object_count or self.instance_count != 0:
                raise TrainingAutotuningContractError(
                    "Detection class counts must equal object_count"
                )
            if self.mask_area_ratio is not None:
                raise TrainingAutotuningContractError(
                    "Detection profile cannot contain mask evidence"
                )
            return
        if class_total != self.instance_count or self.object_count != 0:
            raise TrainingAutotuningContractError(
                "Segmentation class counts must equal instance_count"
            )
        if self.bbox_area_ratio is not None:
            raise TrainingAutotuningContractError(
                "Segmentation profile uses mask_area_ratio, not bbox_area_ratio"
            )

    def to_document(self) -> dict[str, object]:
        return {
            "format": TRAINING_DATASET_PROFILE_FORMAT,
            "canonical_profile": CANONICAL_JSON_PROFILE,
            "task_ref": self.task_ref,
            "identity": self.identity.to_document(),
            "test_access": "denied",
            "train_sample_count": self.train_sample_count,
            "validation_sample_count": self.validation_sample_count,
            "train_group_count": self.train_group_count,
            "validation_group_count": self.validation_group_count,
            "class_counts": [item.to_document() for item in self.class_counts],
            "class_imbalance_ratio": self.class_imbalance_ratio,
            "image_width_px": self.image_width_px.to_document(),
            "image_height_px": self.image_height_px.to_document(),
            "image_aspect_ratio": self.image_aspect_ratio.to_document(),
            "object_count": self.object_count,
            "instance_count": self.instance_count,
            "empty_sample_count": self.empty_sample_count,
            "bbox_area_ratio": _optional_quantile_document(self.bbox_area_ratio),
            "bbox_aspect_ratio": _optional_quantile_document(self.bbox_aspect_ratio),
            "mask_area_ratio": _optional_quantile_document(self.mask_area_ratio),
            "approximation_flags": list(self.approximation_flags),
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingDatasetProfile":
        value = _require_mapping(document, "training dataset profile")
        _require_exact_fields(
            value,
            {
                "format",
                "canonical_profile",
                "task_ref",
                "identity",
                "test_access",
                "train_sample_count",
                "validation_sample_count",
                "train_group_count",
                "validation_group_count",
                "class_counts",
                "class_imbalance_ratio",
                "image_width_px",
                "image_height_px",
                "image_aspect_ratio",
                "object_count",
                "instance_count",
                "empty_sample_count",
                "bbox_area_ratio",
                "bbox_aspect_ratio",
                "mask_area_ratio",
                "approximation_flags",
                "warnings",
            },
            "training dataset profile",
        )
        if value["format"] != TRAINING_DATASET_PROFILE_FORMAT:
            raise TrainingAutotuningContractError(
                "Unsupported training dataset profile format"
            )
        if value["canonical_profile"] != CANONICAL_JSON_PROFILE:
            raise TrainingAutotuningContractError("Unsupported canonical JSON profile")
        if value["test_access"] != "denied":
            raise TrainingAutotuningContractError(
                "Training dataset profile must deny test access"
            )
        raw_classes = _required_list_field(value, "class_counts")
        return cls(
            task_ref=_required_text_field(value, "task_ref"),
            identity=TrainingDatasetIdentity.from_document(value["identity"]),
            train_sample_count=_required_int_field(value, "train_sample_count"),
            validation_sample_count=_required_int_field(
                value, "validation_sample_count"
            ),
            train_group_count=_required_int_field(value, "train_group_count"),
            validation_group_count=_required_int_field(value, "validation_group_count"),
            class_counts=tuple(
                TrainingClassCount.from_document(item) for item in raw_classes
            ),
            class_imbalance_ratio=_optional_float_field(value, "class_imbalance_ratio"),
            image_width_px=QuantileSummary.from_document(value["image_width_px"]),
            image_height_px=QuantileSummary.from_document(value["image_height_px"]),
            image_aspect_ratio=QuantileSummary.from_document(
                value["image_aspect_ratio"]
            ),
            object_count=_required_int_field(value, "object_count"),
            instance_count=_required_int_field(value, "instance_count"),
            empty_sample_count=_required_int_field(value, "empty_sample_count"),
            bbox_area_ratio=_optional_quantile_from_document(value["bbox_area_ratio"]),
            bbox_aspect_ratio=_optional_quantile_from_document(
                value["bbox_aspect_ratio"]
            ),
            mask_area_ratio=_optional_quantile_from_document(value["mask_area_ratio"]),
            approximation_flags=_required_text_tuple_field(
                value, "approximation_flags"
            ),
            warnings=_required_text_tuple_field(value, "warnings"),
        )

    @property
    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self.to_document())

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


@dataclass(frozen=True, slots=True)
class TrainingRecipeSnapshot:
    pretrained: bool
    epochs: int
    batch_size: int
    learning_rate: float
    image_size: int
    validation_fraction: float
    test_fraction: float
    seed: int
    augmentation_recipe_ref: str
    requested_device: str
    executor_id: str
    world_size: int

    def __post_init__(self) -> None:
        if type(self.pretrained) is not bool:
            raise TrainingAutotuningContractError("pretrained must be bool")
        for field_name, lower, upper in (
            ("epochs", 1, 100_000),
            ("batch_size", 1, 65_536),
            ("image_size", 64, 1024),
            ("seed", 0, 2_147_483_647),
            ("world_size", 1, 64),
        ):
            value = getattr(self, field_name)
            if type(value) is not int or not lower <= value <= upper:
                raise TrainingAutotuningContractError(
                    f"{field_name} must be an int in {lower}..{upper}"
                )
        for field_name in (
            "learning_rate",
            "validation_fraction",
            "test_fraction",
        ):
            value = getattr(self, field_name)
            if type(value) is not float or not math.isfinite(value):
                raise TrainingAutotuningContractError(
                    f"{field_name} must be a finite float"
                )
        if not 0.0 < self.learning_rate <= 1.0:
            raise TrainingAutotuningContractError("learning_rate must be in (0, 1]")
        if not 0.1 <= self.validation_fraction <= 0.5:
            raise TrainingAutotuningContractError(
                "validation_fraction must be in 0.1..0.5"
            )
        if not 0.05 <= self.test_fraction <= 0.3:
            raise TrainingAutotuningContractError("test_fraction must be in 0.05..0.3")
        if self.validation_fraction + self.test_fraction > 0.5:
            raise TrainingAutotuningContractError(
                "validation_fraction + test_fraction cannot exceed 0.5"
            )
        if self.augmentation_recipe_ref not in TRAINING_AUGMENTATION_REFS:
            raise TrainingAutotuningContractError("Unsupported augmentation recipe ref")
        if self.requested_device not in {"auto", "cpu", "cuda"}:
            raise TrainingAutotuningContractError("Unsupported requested_device")
        if self.executor_id not in {"local", "ray"}:
            raise TrainingAutotuningContractError("Unsupported executor_id")
        if self.executor_id == "local" and self.world_size != 1:
            raise TrainingAutotuningContractError("Local recipe requires world_size=1")

    def to_document(self) -> dict[str, object]:
        return {
            "pretrained": self.pretrained,
            "epochs": self.epochs,
            "batch_size": self.batch_size,
            "learning_rate": self.learning_rate,
            "image_size": self.image_size,
            "validation_fraction": self.validation_fraction,
            "test_fraction": self.test_fraction,
            "seed": self.seed,
            "augmentation_recipe_ref": self.augmentation_recipe_ref,
            "requested_device": self.requested_device,
            "executor_id": self.executor_id,
            "world_size": self.world_size,
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingRecipeSnapshot":
        value = _require_mapping(document, "training recipe snapshot")
        _require_exact_fields(
            value,
            {
                "pretrained",
                "epochs",
                "batch_size",
                "learning_rate",
                "image_size",
                "validation_fraction",
                "test_fraction",
                "seed",
                "augmentation_recipe_ref",
                "requested_device",
                "executor_id",
                "world_size",
            },
            "training recipe snapshot",
        )
        return cls(
            pretrained=_required_bool_field(value, "pretrained"),
            epochs=_required_int_field(value, "epochs"),
            batch_size=_required_int_field(value, "batch_size"),
            learning_rate=_required_float_field(value, "learning_rate"),
            image_size=_required_int_field(value, "image_size"),
            validation_fraction=_required_float_field(value, "validation_fraction"),
            test_fraction=_required_float_field(value, "test_fraction"),
            seed=_required_int_field(value, "seed"),
            augmentation_recipe_ref=_required_text_field(
                value, "augmentation_recipe_ref"
            ),
            requested_device=_required_text_field(value, "requested_device"),
            executor_id=_required_text_field(value, "executor_id"),
            world_size=_required_int_field(value, "world_size"),
        )

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


@dataclass(frozen=True, slots=True)
class RuntimeCapabilityEvidence:
    capability_digest: str
    evidence_ref: str
    resolved_device: str
    max_safe_batch_size: int
    max_safe_image_size: int

    def __post_init__(self) -> None:
        _require_digest(self.capability_digest, "capability_digest")
        _require_text(self.evidence_ref, "evidence_ref")
        if self.resolved_device not in {"cpu", "cuda"}:
            raise TrainingAutotuningContractError("resolved_device must be cpu or cuda")
        if type(self.max_safe_batch_size) is not int or not (
            1 <= self.max_safe_batch_size <= 65_536
        ):
            raise TrainingAutotuningContractError(
                "max_safe_batch_size must be in 1..65536"
            )
        if type(self.max_safe_image_size) is not int or not (
            64 <= self.max_safe_image_size <= 1024
        ):
            raise TrainingAutotuningContractError(
                "max_safe_image_size must be in 64..1024"
            )

    def to_document(self) -> dict[str, object]:
        return {
            "capability_digest": self.capability_digest,
            "evidence_ref": self.evidence_ref,
            "resolved_device": self.resolved_device,
            "max_safe_batch_size": self.max_safe_batch_size,
            "max_safe_image_size": self.max_safe_image_size,
        }

    @classmethod
    def from_document(cls, document: object) -> "RuntimeCapabilityEvidence":
        value = _require_mapping(document, "runtime capability evidence")
        _require_exact_fields(
            value,
            {
                "capability_digest",
                "evidence_ref",
                "resolved_device",
                "max_safe_batch_size",
                "max_safe_image_size",
            },
            "runtime capability evidence",
        )
        return cls(
            capability_digest=_required_text_field(value, "capability_digest"),
            evidence_ref=_required_text_field(value, "evidence_ref"),
            resolved_device=_required_text_field(value, "resolved_device"),
            max_safe_batch_size=_required_int_field(value, "max_safe_batch_size"),
            max_safe_image_size=_required_int_field(value, "max_safe_image_size"),
        )


@dataclass(frozen=True, slots=True)
class TrainingRecipeAdviceRequest:
    task_ref: str
    architecture: str
    backend_ref: str
    model_family: str
    program_mode: str
    mode_policy_digest: str
    search_policy_revision: str
    dataset_profile: TrainingDatasetProfile
    current_recipe: TrainingRecipeSnapshot
    runtime_capability: RuntimeCapabilityEvidence | None = None

    def __post_init__(self) -> None:
        if self.task_ref not in _TASK_REFS:
            raise TrainingAutotuningContractError(
                f"Unsupported training task: {self.task_ref!r}"
            )
        for field_name in (
            "architecture",
            "backend_ref",
            "model_family",
            "program_mode",
            "search_policy_revision",
        ):
            _require_text(getattr(self, field_name), field_name)
        _require_digest(self.mode_policy_digest, "mode_policy_digest")
        if not isinstance(self.dataset_profile, TrainingDatasetProfile):
            raise TypeError("dataset_profile must be TrainingDatasetProfile")
        if self.dataset_profile.task_ref != self.task_ref:
            raise TrainingAutotuningContractError(
                "Dataset profile task does not match request task"
            )
        if not isinstance(self.current_recipe, TrainingRecipeSnapshot):
            raise TypeError("current_recipe must be TrainingRecipeSnapshot")
        if self.runtime_capability is not None and not isinstance(
            self.runtime_capability, RuntimeCapabilityEvidence
        ):
            raise TypeError(
                "runtime_capability must be RuntimeCapabilityEvidence or None"
            )

    def to_document(self) -> dict[str, object]:
        return {
            "format": TRAINING_RECIPE_ADVICE_REQUEST_FORMAT,
            "canonical_profile": CANONICAL_JSON_PROFILE,
            "task_ref": self.task_ref,
            "architecture": self.architecture,
            "backend_ref": self.backend_ref,
            "model_family": self.model_family,
            "program_mode": self.program_mode,
            "mode_policy_digest": self.mode_policy_digest,
            "search_policy_revision": self.search_policy_revision,
            "dataset_profile": self.dataset_profile.to_document(),
            "current_recipe": self.current_recipe.to_document(),
            "runtime_capability": (
                self.runtime_capability.to_document()
                if self.runtime_capability is not None
                else None
            ),
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingRecipeAdviceRequest":
        value = _require_mapping(document, "training recipe advice request")
        _require_exact_fields(
            value,
            {
                "format",
                "canonical_profile",
                "task_ref",
                "architecture",
                "backend_ref",
                "model_family",
                "program_mode",
                "mode_policy_digest",
                "search_policy_revision",
                "dataset_profile",
                "current_recipe",
                "runtime_capability",
            },
            "training recipe advice request",
        )
        if value["format"] != TRAINING_RECIPE_ADVICE_REQUEST_FORMAT:
            raise TrainingAutotuningContractError(
                "Unsupported training recipe advice request format"
            )
        if value["canonical_profile"] != CANONICAL_JSON_PROFILE:
            raise TrainingAutotuningContractError("Unsupported canonical JSON profile")
        runtime = value["runtime_capability"]
        return cls(
            task_ref=_required_text_field(value, "task_ref"),
            architecture=_required_text_field(value, "architecture"),
            backend_ref=_required_text_field(value, "backend_ref"),
            model_family=_required_text_field(value, "model_family"),
            program_mode=_required_text_field(value, "program_mode"),
            mode_policy_digest=_required_text_field(value, "mode_policy_digest"),
            search_policy_revision=_required_text_field(
                value, "search_policy_revision"
            ),
            dataset_profile=TrainingDatasetProfile.from_document(
                value["dataset_profile"]
            ),
            current_recipe=TrainingRecipeSnapshot.from_document(
                value["current_recipe"]
            ),
            runtime_capability=(
                None
                if runtime is None
                else RuntimeCapabilityEvidence.from_document(runtime)
            ),
        )

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


@dataclass(frozen=True, slots=True)
class RecipePatchEntry:
    field: str
    before: RecipePatchValue
    after: RecipePatchValue
    rationale_code: str
    evidence_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.field not in ADVISABLE_RECIPE_FIELDS:
            raise TrainingAutotuningContractError(
                f"Unsupported recipe patch field: {self.field!r}"
            )
        _require_patch_value(self.before, "before")
        _require_patch_value(self.after, "after")
        if type(self.before) is not type(self.after) or self.before == self.after:
            raise TrainingAutotuningContractError(
                "Recipe patch before/after must have one type and differ"
            )
        _require_text(self.rationale_code, "rationale_code")
        _require_sorted_unique_text(self.evidence_refs, "evidence_refs")

    def to_document(self) -> dict[str, object]:
        return {
            "field": self.field,
            "before": self.before,
            "after": self.after,
            "rationale_code": self.rationale_code,
            "evidence_refs": list(self.evidence_refs),
        }

    @classmethod
    def from_document(cls, document: object) -> "RecipePatchEntry":
        value = _require_mapping(document, "recipe patch")
        _require_exact_fields(
            value,
            {"field", "before", "after", "rationale_code", "evidence_refs"},
            "recipe patch",
        )
        return cls(
            field=_required_text_field(value, "field"),
            before=_required_patch_field(value, "before"),
            after=_required_patch_field(value, "after"),
            rationale_code=_required_text_field(value, "rationale_code"),
            evidence_refs=_required_text_tuple_field(value, "evidence_refs"),
        )


@dataclass(frozen=True, slots=True)
class RecipeUnchangedReason:
    field: str
    reason_code: str

    def __post_init__(self) -> None:
        if self.field not in ADVISABLE_RECIPE_FIELDS:
            raise TrainingAutotuningContractError(
                f"Unsupported unchanged recipe field: {self.field!r}"
            )
        _require_text(self.reason_code, "reason_code")

    def to_document(self) -> dict[str, str]:
        return {"field": self.field, "reason_code": self.reason_code}

    @classmethod
    def from_document(cls, document: object) -> "RecipeUnchangedReason":
        value = _require_mapping(document, "recipe unchanged reason")
        _require_exact_fields(
            value,
            {"field", "reason_code"},
            "recipe unchanged reason",
        )
        return cls(
            field=_required_text_field(value, "field"),
            reason_code=_required_text_field(value, "reason_code"),
        )


@dataclass(frozen=True, slots=True)
class TrainingRecipeAdvice:
    request_digest: str
    dataset_profile_digest: str
    current_recipe_digest: str
    mode_policy_digest: str
    advisor_policy_ref: str
    advisor_policy_revision: str
    search_policy_ref: str
    search_policy_revision: str
    search_policy_digest: str
    proposed_patch: tuple[RecipePatchEntry, ...]
    unchanged_reasons: tuple[RecipeUnchangedReason, ...]
    warnings: tuple[str, ...]

    def __post_init__(self) -> None:
        for field_name in (
            "request_digest",
            "dataset_profile_digest",
            "current_recipe_digest",
            "mode_policy_digest",
            "search_policy_digest",
        ):
            _require_digest(getattr(self, field_name), field_name)
        _require_text(self.advisor_policy_ref, "advisor_policy_ref")
        _require_text(self.advisor_policy_revision, "advisor_policy_revision")
        _require_text(self.search_policy_ref, "search_policy_ref")
        _require_text(self.search_policy_revision, "search_policy_revision")
        patch_fields = tuple(item.field for item in self.proposed_patch)
        unchanged_fields = tuple(item.field for item in self.unchanged_reasons)
        if any(not isinstance(item, RecipePatchEntry) for item in self.proposed_patch):
            raise TypeError("proposed_patch must contain RecipePatchEntry")
        if any(
            not isinstance(item, RecipeUnchangedReason)
            for item in self.unchanged_reasons
        ):
            raise TypeError("unchanged_reasons must contain RecipeUnchangedReason")
        if len(patch_fields) != len(set(patch_fields)) or len(unchanged_fields) != len(
            set(unchanged_fields)
        ):
            raise TrainingAutotuningContractError(
                "Advice contains duplicate recipe fields"
            )
        if set(patch_fields) & set(unchanged_fields):
            raise TrainingAutotuningContractError(
                "Advice field cannot be both changed and unchanged"
            )
        if set(patch_fields) | set(unchanged_fields) != set(ADVISABLE_RECIPE_FIELDS):
            raise TrainingAutotuningContractError(
                "Advice must account for every advisable recipe field"
            )
        if patch_fields != tuple(
            field for field in ADVISABLE_RECIPE_FIELDS if field in patch_fields
        ):
            raise TrainingAutotuningContractError(
                "Recipe patches must follow canonical field order"
            )
        if unchanged_fields != tuple(
            field for field in ADVISABLE_RECIPE_FIELDS if field in unchanged_fields
        ):
            raise TrainingAutotuningContractError(
                "Unchanged reasons must follow canonical field order"
            )
        _require_sorted_unique_text(self.warnings, "warnings")

    def to_document(self) -> dict[str, object]:
        return {
            "format": TRAINING_RECIPE_ADVICE_FORMAT,
            "canonical_profile": CANONICAL_JSON_PROFILE,
            "request_digest": self.request_digest,
            "dataset_profile_digest": self.dataset_profile_digest,
            "current_recipe_digest": self.current_recipe_digest,
            "mode_policy_digest": self.mode_policy_digest,
            "advisor_policy_ref": self.advisor_policy_ref,
            "advisor_policy_revision": self.advisor_policy_revision,
            "search_policy_ref": self.search_policy_ref,
            "search_policy_revision": self.search_policy_revision,
            "search_policy_digest": self.search_policy_digest,
            "proposed_patch": [item.to_document() for item in self.proposed_patch],
            "unchanged_reasons": [
                item.to_document() for item in self.unchanged_reasons
            ],
            "warnings": list(self.warnings),
        }

    @property
    def changed_dimensions(self) -> tuple[str, ...]:
        return tuple(item.field for item in self.proposed_patch)

    @classmethod
    def from_document(cls, document: object) -> "TrainingRecipeAdvice":
        value = _require_mapping(document, "training recipe advice")
        _require_exact_fields(
            value,
            {
                "format",
                "canonical_profile",
                "request_digest",
                "dataset_profile_digest",
                "current_recipe_digest",
                "mode_policy_digest",
                "advisor_policy_ref",
                "advisor_policy_revision",
                "search_policy_ref",
                "search_policy_revision",
                "search_policy_digest",
                "proposed_patch",
                "unchanged_reasons",
                "warnings",
            },
            "training recipe advice",
        )
        if value["format"] != TRAINING_RECIPE_ADVICE_FORMAT:
            raise TrainingAutotuningContractError(
                "Unsupported training recipe advice format"
            )
        if value["canonical_profile"] != CANONICAL_JSON_PROFILE:
            raise TrainingAutotuningContractError("Unsupported canonical JSON profile")
        return cls(
            request_digest=_required_text_field(value, "request_digest"),
            dataset_profile_digest=_required_text_field(
                value, "dataset_profile_digest"
            ),
            current_recipe_digest=_required_text_field(value, "current_recipe_digest"),
            mode_policy_digest=_required_text_field(value, "mode_policy_digest"),
            advisor_policy_ref=_required_text_field(value, "advisor_policy_ref"),
            advisor_policy_revision=_required_text_field(
                value, "advisor_policy_revision"
            ),
            search_policy_ref=_required_text_field(value, "search_policy_ref"),
            search_policy_revision=_required_text_field(
                value, "search_policy_revision"
            ),
            search_policy_digest=_required_text_field(value, "search_policy_digest"),
            proposed_patch=tuple(
                RecipePatchEntry.from_document(item)
                for item in _required_list_field(value, "proposed_patch")
            ),
            unchanged_reasons=tuple(
                RecipeUnchangedReason.from_document(item)
                for item in _required_list_field(value, "unchanged_reasons")
            ),
            warnings=_required_text_tuple_field(value, "warnings"),
        )

    @property
    def canonical_bytes(self) -> bytes:
        return canonical_json_bytes(self.to_document())

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


def _optional_quantile_document(
    value: QuantileSummary | None,
) -> dict[str, float] | None:
    return value.to_document() if value is not None else None


def _optional_quantile_from_document(value: object) -> QuantileSummary | None:
    return None if value is None else QuantileSummary.from_document(value)


def _require_mapping(value: object, field_name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TrainingAutotuningContractError(f"{field_name} must be an object")
    if any(type(key) is not str for key in value):
        raise TrainingAutotuningContractError(
            f"{field_name} object keys must be strings"
        )
    return value


def _require_exact_fields(
    value: Mapping[str, object],
    expected: set[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise TrainingAutotuningContractError(f"{field_name} fields differ")


def _require_text(value: object, field_name: str) -> str:
    if type(value) is not str or not value.strip():
        raise TrainingAutotuningContractError(f"{field_name} must be non-empty str")
    return value


def _require_digest(value: object, field_name: str) -> str:
    try:
        return validate_sha256_digest(value)
    except ValueError as exc:
        raise TrainingAutotuningContractError(
            f"{field_name} must be a canonical SHA-256 digest"
        ) from exc


def _required_text_field(value: Mapping[str, object], field_name: str) -> str:
    return _require_text(value[field_name], field_name)


def _required_int_field(value: Mapping[str, object], field_name: str) -> int:
    candidate = value[field_name]
    if type(candidate) is not int:
        raise TrainingAutotuningContractError(f"{field_name} must be int")
    return candidate


def _required_bool_field(value: Mapping[str, object], field_name: str) -> bool:
    candidate = value[field_name]
    if type(candidate) is not bool:
        raise TrainingAutotuningContractError(f"{field_name} must be bool")
    return candidate


def _required_float_field(value: Mapping[str, object], field_name: str) -> float:
    candidate = value[field_name]
    if type(candidate) not in {int, float} or not math.isfinite(float(candidate)):
        raise TrainingAutotuningContractError(f"{field_name} must be finite number")
    return float(candidate)


def _optional_float_field(value: Mapping[str, object], field_name: str) -> float | None:
    candidate = value[field_name]
    return None if candidate is None else _required_float_field(value, field_name)


def _required_list_field(value: Mapping[str, object], field_name: str) -> list[object]:
    candidate = value[field_name]
    if type(candidate) is not list:
        raise TrainingAutotuningContractError(f"{field_name} must be an array")
    return candidate


def _required_text_tuple_field(
    value: Mapping[str, object], field_name: str
) -> tuple[str, ...]:
    result = tuple(
        _require_text(item, f"{field_name}[]")
        for item in _required_list_field(value, field_name)
    )
    return result


def _require_sorted_unique_text(values: tuple[str, ...], field_name: str) -> None:
    if type(values) is not tuple:
        raise TrainingAutotuningContractError(f"{field_name} must be tuple")
    for value in values:
        _require_text(value, f"{field_name}[]")
    if values != tuple(sorted(set(values))):
        raise TrainingAutotuningContractError(f"{field_name} must be sorted and unique")


def _require_patch_value(value: object, field_name: str) -> RecipePatchValue:
    if type(value) not in {str, int, float, bool}:
        raise TrainingAutotuningContractError(
            f"Recipe patch {field_name} has unsupported type"
        )
    if type(value) is str and not value:
        raise TrainingAutotuningContractError(
            f"Recipe patch {field_name} cannot be empty"
        )
    if type(value) is float and not math.isfinite(value):
        raise TrainingAutotuningContractError(
            f"Recipe patch {field_name} must be finite"
        )
    return value


def _required_patch_field(
    value: Mapping[str, object], field_name: str
) -> RecipePatchValue:
    return _require_patch_value(value[field_name], field_name)


__all__ = [
    "ADVISABLE_RECIPE_FIELDS",
    "AUGMENTATION_OFF_REF",
    "AUGMENTATION_STANDARD_REF",
    "DRAFT_DATASET_CONTEXT",
    "FROZEN_DATASET_CONTEXT",
    "RecipePatchEntry",
    "RecipeUnchangedReason",
    "RuntimeCapabilityEvidence",
    "TRAINING_AUGMENTATION_REFS",
    "TRAINING_DATASET_PROFILE_FORMAT",
    "TRAINING_RECIPE_ADVICE_FORMAT",
    "TRAINING_RECIPE_ADVICE_REQUEST_FORMAT",
    "TrainingAutotuningContractError",
    "TrainingClassCount",
    "TrainingDatasetIdentity",
    "TrainingDatasetProfile",
    "TrainingRecipeAdvice",
    "TrainingRecipeAdviceRequest",
    "TrainingRecipeSnapshot",
    "QuantileSummary",
]
