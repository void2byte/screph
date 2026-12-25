"""Closed versioned recipe search-space policies for the AT-1 slice."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from types import MappingProxyType

from project_core import CANONICAL_JSON_PROFILE, canonical_json_digest

from .contracts import TRAINING_AUGMENTATION_REFS
from ..model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    training_backend_for_model,
    training_model_definition,
    validate_training_model_image_size,
)
from ..training_mode_policy import (
    GENERAL_PROGRAM_MODE_ID,
    GUI_AUTOMATION_PROGRAM_MODE_ID,
    INDUSTRIAL_PROGRAM_MODE_ID,
    UAV_PROGRAM_MODE_ID,
    require_training_model_allowed,
)

TRAINING_SEARCH_SPACE_POLICY_FORMAT = "screph.training-search-space-policy.v1"
TRAINING_SEARCH_SPACE_POLICY_REVISION = "1.0.0"
MVP_MODEL_FAMILY_KIND = "exact_architecture"


class TrainingSearchSpacePolicyError(ValueError):
    """Raised when no exact qualified search-space policy exists."""


@dataclass(frozen=True, slots=True)
class TrainingSearchSpacePolicy:
    policy_ref: str
    policy_revision: str
    task_ref: str
    backend_ref: str
    model_family: str
    architecture: str
    program_mode: str
    learning_rate_min: float
    learning_rate_max: float
    default_learning_rate: float
    batch_sizes: tuple[int, ...]
    image_sizes: tuple[int, ...]
    default_image_size: int
    augmentation_recipe_refs: tuple[str, ...]
    advice_evidence_refs: tuple[str, ...]
    study_qualified: bool = False
    study_evidence_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for field_name in (
            "policy_ref",
            "policy_revision",
            "task_ref",
            "backend_ref",
            "model_family",
            "architecture",
            "program_mode",
        ):
            value = getattr(self, field_name)
            if type(value) is not str or not value:
                raise TrainingSearchSpacePolicyError(
                    f"{field_name} must be non-empty str"
                )
        if self.model_family != self.architecture:
            raise TrainingSearchSpacePolicyError(
                "AT-1 model_family must equal exact architecture"
            )
        try:
            model = training_model_definition(self.task_ref, self.architecture)
            backend = training_backend_for_model(self.task_ref, self.architecture)
            if backend.backend_ref != self.backend_ref:
                raise TrainingSearchSpacePolicyError(
                    "Search-space backend does not match model catalog"
                )
            require_training_model_allowed(
                self.program_mode,
                self.task_ref,
                self.architecture,
            )
        except TrainingSearchSpacePolicyError:
            raise
        except ValueError as exc:
            raise TrainingSearchSpacePolicyError(
                "Search-space model is not allowed by the current catalog/policy"
            ) from exc
        rates = (
            self.learning_rate_min,
            self.default_learning_rate,
            self.learning_rate_max,
        )
        if any(type(value) is not float or not math.isfinite(value) for value in rates):
            raise TrainingSearchSpacePolicyError(
                "Learning-rate policy values must be finite floats"
            )
        if not 0.0 < rates[0] <= rates[1] <= rates[2] <= 1.0:
            raise TrainingSearchSpacePolicyError(
                "Learning-rate policy values are not ordered"
            )
        _require_sorted_unique_positive_ints(self.batch_sizes, "batch_sizes")
        _require_sorted_unique_positive_ints(self.image_sizes, "image_sizes")
        if self.default_image_size not in self.image_sizes:
            raise TrainingSearchSpacePolicyError(
                "default_image_size must belong to image_sizes"
            )
        try:
            for image_size in self.image_sizes:
                validate_training_model_image_size(
                    self.task_ref,
                    self.architecture,
                    image_size,
                )
        except ValueError as exc:
            raise TrainingSearchSpacePolicyError(
                "Search-space image size violates the model catalog"
            ) from exc
        if model.fixed_image_size is not None and self.image_sizes != (
            model.fixed_image_size,
        ):
            raise TrainingSearchSpacePolicyError(
                "Fixed-size model policy must expose one exact image size"
            )
        if self.augmentation_recipe_refs != TRAINING_AUGMENTATION_REFS:
            raise TrainingSearchSpacePolicyError(
                "AT-1 policy must expose the qualified off/standard recipes"
            )
        _require_sorted_unique_text(
            self.advice_evidence_refs,
            "advice_evidence_refs",
            require_non_empty=True,
        )
        if type(self.study_qualified) is not bool:
            raise TrainingSearchSpacePolicyError("study_qualified must be bool")
        _require_sorted_unique_text(
            self.study_evidence_refs,
            "study_evidence_refs",
            require_non_empty=False,
        )
        if self.study_qualified != bool(self.study_evidence_refs):
            raise TrainingSearchSpacePolicyError(
                "Study qualification and evidence refs must agree"
            )

    @property
    def registry_key(self) -> tuple[str, str, str, str, str]:
        return (
            self.task_ref,
            self.backend_ref,
            self.model_family,
            self.program_mode,
            self.policy_revision,
        )

    def to_document(self) -> dict[str, object]:
        return {
            "format": TRAINING_SEARCH_SPACE_POLICY_FORMAT,
            "canonical_profile": CANONICAL_JSON_PROFILE,
            "policy_ref": self.policy_ref,
            "policy_revision": self.policy_revision,
            "model_family_kind": MVP_MODEL_FAMILY_KIND,
            "task_ref": self.task_ref,
            "backend_ref": self.backend_ref,
            "model_family": self.model_family,
            "architecture": self.architecture,
            "program_mode": self.program_mode,
            "dimensions": {
                "learning_rate": {
                    "scale": "log",
                    "minimum": self.learning_rate_min,
                    "maximum": self.learning_rate_max,
                    "default": self.default_learning_rate,
                },
                "batch_size": list(self.batch_sizes),
                "image_size": list(self.image_sizes),
                "default_image_size": self.default_image_size,
                "augmentation_recipe_ref": list(self.augmentation_recipe_refs),
            },
            "advice_evidence_refs": list(self.advice_evidence_refs),
            "study_qualified": self.study_qualified,
            "study_evidence_refs": list(self.study_evidence_refs),
        }

    @classmethod
    def from_document(cls, document: object) -> "TrainingSearchSpacePolicy":
        value = _mapping(document, "search-space policy")
        expected = {
            "format",
            "canonical_profile",
            "policy_ref",
            "policy_revision",
            "model_family_kind",
            "task_ref",
            "backend_ref",
            "model_family",
            "architecture",
            "program_mode",
            "dimensions",
            "advice_evidence_refs",
            "study_qualified",
            "study_evidence_refs",
        }
        if set(value) != expected:
            raise TrainingSearchSpacePolicyError("Search-space policy fields differ")
        if value["format"] != TRAINING_SEARCH_SPACE_POLICY_FORMAT:
            raise TrainingSearchSpacePolicyError(
                "Unsupported search-space policy format"
            )
        if value["canonical_profile"] != CANONICAL_JSON_PROFILE:
            raise TrainingSearchSpacePolicyError("Unsupported canonical JSON profile")
        if value["model_family_kind"] != MVP_MODEL_FAMILY_KIND:
            raise TrainingSearchSpacePolicyError("Unsupported model-family policy kind")
        dimensions = _mapping(value["dimensions"], "dimensions")
        if set(dimensions) != {
            "learning_rate",
            "batch_size",
            "image_size",
            "default_image_size",
            "augmentation_recipe_ref",
        }:
            raise TrainingSearchSpacePolicyError(
                "Search-space dimensions fields differ"
            )
        learning_rate = _mapping(dimensions["learning_rate"], "learning_rate")
        if set(learning_rate) != {"scale", "minimum", "maximum", "default"}:
            raise TrainingSearchSpacePolicyError(
                "Learning-rate dimension fields differ"
            )
        if learning_rate["scale"] != "log":
            raise TrainingSearchSpacePolicyError(
                "Learning-rate dimension must use log scale"
            )
        return cls(
            policy_ref=_text(value["policy_ref"], "policy_ref"),
            policy_revision=_text(value["policy_revision"], "policy_revision"),
            task_ref=_text(value["task_ref"], "task_ref"),
            backend_ref=_text(value["backend_ref"], "backend_ref"),
            model_family=_text(value["model_family"], "model_family"),
            architecture=_text(value["architecture"], "architecture"),
            program_mode=_text(value["program_mode"], "program_mode"),
            learning_rate_min=_number(
                learning_rate["minimum"], "learning_rate.minimum"
            ),
            learning_rate_max=_number(
                learning_rate["maximum"], "learning_rate.maximum"
            ),
            default_learning_rate=_number(
                learning_rate["default"], "learning_rate.default"
            ),
            batch_sizes=_int_tuple(dimensions["batch_size"], "batch_size"),
            image_sizes=_int_tuple(dimensions["image_size"], "image_size"),
            default_image_size=_integer(
                dimensions["default_image_size"], "default_image_size"
            ),
            augmentation_recipe_refs=_text_tuple(
                dimensions["augmentation_recipe_ref"],
                "augmentation_recipe_ref",
            ),
            advice_evidence_refs=_text_tuple(
                value["advice_evidence_refs"], "advice_evidence_refs"
            ),
            study_qualified=_boolean(value["study_qualified"], "study_qualified"),
            study_evidence_refs=_text_tuple(
                value["study_evidence_refs"], "study_evidence_refs"
            ),
        )

    @property
    def canonical_digest(self) -> str:
        return canonical_json_digest(self.to_document())


@dataclass(frozen=True, slots=True)
class _ModelSpaceSpec:
    task_ref: str
    architecture: str
    learning_rate_min: float
    learning_rate_max: float
    default_learning_rate: float
    batch_sizes: tuple[int, ...]
    image_sizes: tuple[int, ...]
    default_image_size: int
    program_modes: tuple[str, ...]


_MODEL_SPACE_SPECS = (
    _ModelSpaceSpec(
        CLASSIFICATION_TASK_REF,
        "mobilenet_v3_small",
        0.0001,
        0.003,
        0.001,
        (4, 8, 16, 32),
        (160, 192, 224, 256),
        224,
        (GENERAL_PROGRAM_MODE_ID, GUI_AUTOMATION_PROGRAM_MODE_ID),
    ),
    _ModelSpaceSpec(
        CLASSIFICATION_TASK_REF,
        "convnext_tiny",
        0.00005,
        0.001,
        0.0005,
        (2, 4, 8, 16),
        (224, 256, 320),
        224,
        (INDUSTRIAL_PROGRAM_MODE_ID,),
    ),
    _ModelSpaceSpec(
        DETECTION_TASK_REF,
        "fasterrcnn_mobilenet_v3_large_320_fpn",
        0.00005,
        0.001,
        0.0005,
        (1, 2, 4),
        (320, 384, 448, 512),
        320,
        (GENERAL_PROGRAM_MODE_ID, GUI_AUTOMATION_PROGRAM_MODE_ID),
    ),
    _ModelSpaceSpec(
        DETECTION_TASK_REF,
        "fasterrcnn_resnet50_fpn_v2",
        0.00002,
        0.0008,
        0.0002,
        (1, 2, 4),
        (384, 512, 640),
        512,
        (INDUSTRIAL_PROGRAM_MODE_ID, UAV_PROGRAM_MODE_ID),
    ),
    _ModelSpaceSpec(
        INSTANCE_SEGMENTATION_TASK_REF,
        "maskrcnn_resnet50_fpn",
        0.00002,
        0.0008,
        0.0002,
        (1, 2, 4),
        (384, 512, 640),
        512,
        (
            GENERAL_PROGRAM_MODE_ID,
            GUI_AUTOMATION_PROGRAM_MODE_ID,
            UAV_PROGRAM_MODE_ID,
        ),
    ),
    _ModelSpaceSpec(
        INSTANCE_SEGMENTATION_TASK_REF,
        "maskrcnn_resnet50_fpn_v2",
        0.00001,
        0.0005,
        0.0001,
        (1, 2),
        (512, 640),
        512,
        (INDUSTRIAL_PROGRAM_MODE_ID,),
    ),
)

_ADVICE_EVIDENCE_REFS = (
    "docs/architecture/ADR_029_TRAINING_AUTOTUNING_AND_AGENT_BOUNDARY.md",
    "tests/test_training_autotuning_advisor.py",
)


def _build_policy(
    spec: _ModelSpaceSpec, program_mode: str
) -> TrainingSearchSpacePolicy:
    backend = training_backend_for_model(spec.task_ref, spec.architecture)
    task_token = spec.task_ref.split(".", 1)[0]
    return TrainingSearchSpacePolicy(
        policy_ref=(
            f"training-search:{program_mode}:{task_token}:{spec.architecture}:v1"
        ),
        policy_revision=TRAINING_SEARCH_SPACE_POLICY_REVISION,
        task_ref=spec.task_ref,
        backend_ref=backend.backend_ref,
        model_family=spec.architecture,
        architecture=spec.architecture,
        program_mode=program_mode,
        learning_rate_min=spec.learning_rate_min,
        learning_rate_max=spec.learning_rate_max,
        default_learning_rate=spec.default_learning_rate,
        batch_sizes=spec.batch_sizes,
        image_sizes=spec.image_sizes,
        default_image_size=spec.default_image_size,
        augmentation_recipe_refs=TRAINING_AUGMENTATION_REFS,
        advice_evidence_refs=_ADVICE_EVIDENCE_REFS,
    )


def _require_sorted_unique_positive_ints(
    values: tuple[int, ...], field_name: str
) -> None:
    if type(values) is not tuple or not values:
        raise TrainingSearchSpacePolicyError(f"{field_name} must be non-empty tuple")
    if any(type(value) is not int or value < 1 for value in values):
        raise TrainingSearchSpacePolicyError(f"{field_name} must contain positive ints")
    if values != tuple(sorted(set(values))):
        raise TrainingSearchSpacePolicyError(f"{field_name} must be sorted and unique")


def _require_sorted_unique_text(
    values: tuple[str, ...],
    field_name: str,
    *,
    require_non_empty: bool,
) -> None:
    if type(values) is not tuple or (require_non_empty and not values):
        raise TrainingSearchSpacePolicyError(f"{field_name} must be tuple")
    if any(type(value) is not str or not value for value in values):
        raise TrainingSearchSpacePolicyError(
            f"{field_name} must contain non-empty strings"
        )
    if values != tuple(sorted(set(values))):
        raise TrainingSearchSpacePolicyError(f"{field_name} must be sorted and unique")


def _mapping(value: object, field_name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TrainingSearchSpacePolicyError(f"{field_name} must be an object")
    return value


def _text(value: object, field_name: str) -> str:
    if type(value) is not str or not value:
        raise TrainingSearchSpacePolicyError(f"{field_name} must be non-empty str")
    return value


def _number(value: object, field_name: str) -> float:
    if type(value) not in {int, float} or not math.isfinite(float(value)):
        raise TrainingSearchSpacePolicyError(f"{field_name} must be finite number")
    return float(value)


def _integer(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise TrainingSearchSpacePolicyError(f"{field_name} must be int")
    return value


def _boolean(value: object, field_name: str) -> bool:
    if type(value) is not bool:
        raise TrainingSearchSpacePolicyError(f"{field_name} must be bool")
    return value


def _array(value: object, field_name: str) -> list[object]:
    if type(value) is not list:
        raise TrainingSearchSpacePolicyError(f"{field_name} must be an array")
    return value


def _text_tuple(value: object, field_name: str) -> tuple[str, ...]:
    return tuple(_text(item, f"{field_name}[]") for item in _array(value, field_name))


def _int_tuple(value: object, field_name: str) -> tuple[int, ...]:
    return tuple(
        _integer(item, f"{field_name}[]") for item in _array(value, field_name)
    )


_POLICIES = tuple(
    _build_policy(spec, program_mode)
    for spec in _MODEL_SPACE_SPECS
    for program_mode in spec.program_modes
)
_POLICY_BY_KEY: Mapping[tuple[str, str, str, str, str], TrainingSearchSpacePolicy] = (
    MappingProxyType({policy.registry_key: policy for policy in _POLICIES})
)
if len(_POLICY_BY_KEY) != len(_POLICIES):
    raise RuntimeError("Duplicate training search-space policy key")


def training_search_space_policies() -> tuple[TrainingSearchSpacePolicy, ...]:
    return _POLICIES


def training_search_space_policy(
    *,
    task_ref: str,
    backend_ref: str,
    model_family: str,
    program_mode: str,
    policy_revision: str = TRAINING_SEARCH_SPACE_POLICY_REVISION,
) -> TrainingSearchSpacePolicy:
    key = (
        str(task_ref),
        str(backend_ref),
        str(model_family),
        str(program_mode),
        str(policy_revision),
    )
    try:
        return _POLICY_BY_KEY[key]
    except KeyError as exc:
        raise TrainingSearchSpacePolicyError(
            "No exact qualified training search-space policy for "
            f"task={key[0]!r}, backend={key[1]!r}, family={key[2]!r}, "
            f"mode={key[3]!r}, revision={key[4]!r}"
        ) from exc


__all__ = [
    "MVP_MODEL_FAMILY_KIND",
    "TRAINING_SEARCH_SPACE_POLICY_FORMAT",
    "TRAINING_SEARCH_SPACE_POLICY_REVISION",
    "TrainingSearchSpacePolicy",
    "TrainingSearchSpacePolicyError",
    "training_search_space_policies",
    "training_search_space_policy",
]
