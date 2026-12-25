"""Versioned contracts for user goals and native CV recipe references."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import re
from typing import Any

from .parameters import RecipeParameter, validate_parameter_definitions


TASK_CATALOG_SCHEMA_VERSION = "0.2.0"
_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]*$")
_SEMVER_PATTERN = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


class TaskMaturity(str, Enum):
    INTERNAL = "internal"
    DEFERRED = "deferred"
    EXPERIMENTAL = "experimental"
    PREVIEW = "preview"
    SUPPORTED = "supported"
    DEPRECATED = "deprecated"


class RecipeSupport(str, Enum):
    EXPERIMENTAL = "experimental"
    PREVIEW = "preview"
    SUPPORTED = "supported"
    DEPRECATED = "deprecated"


class RecipeKind(str, Enum):
    LINEAR_PIPELINE = "linear_pipeline"
    METHOD_GRAPH = "method_graph"
    SEQUENCE_PROVIDER = "sequence_provider"
    INDUSTRIAL_PLAN = "industrial_plan"
    UAV_PLAN = "uav_plan"
    ACTION_CV_HANDOFF = "action_cv_handoff"


class SourceKind(str, Enum):
    IMAGE = "image"
    ROI = "roi"
    IMAGE_PAIR = "image_pair"
    FRAME_RANGE = "frame_range"
    SERIES = "series"
    ACTION_BUNDLE = "action_bundle"


class DataEgress(str, Enum):
    LOCAL_ONLY = "local_only"
    OPTIONAL_NETWORK = "optional_network"
    REQUIRED_NETWORK = "required_network"


class CatalogReadinessState(str, Enum):
    READY = "ready"
    NEEDS_SETUP = "needs_setup"
    BLOCKED = "blocked"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"
    CHECKING = "checking"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class TaskInputSlot:
    slot_id: str
    source_kind: SourceKind
    required: bool = True
    cardinality: str = "one"

    def __post_init__(self) -> None:
        _validate_id(self.slot_id, field_name="slot_id")
        source_kind = (
            self.source_kind
            if isinstance(self.source_kind, SourceKind)
            else SourceKind(str(self.source_kind))
        )
        object.__setattr__(self, "source_kind", source_kind)
        if self.cardinality not in {"one", "one_or_more", "exactly_two"}:
            raise ValueError(
                f"Unsupported task input cardinality: {self.cardinality!r}."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "source_kind": self.source_kind.value,
            "required": self.required,
            "cardinality": self.cardinality,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TaskInputSlot":
        return cls(
            slot_id=str(payload.get("slot_id") or ""),
            source_kind=SourceKind(
                str(payload.get("source_kind") or "")
            ),
            required=bool(payload.get("required", True)),
            cardinality=str(payload.get("cardinality") or "one"),
        )


@dataclass(frozen=True, slots=True)
class TaskDefinition:
    task_id: str
    task_version: str
    title: str
    summary: str
    category: str
    cv_modes: tuple[str, ...]
    input_slots: tuple[TaskInputSlot, ...]
    output_contract_id: str
    recipe_ids: tuple[str, ...]
    default_recipe_id: str
    maturity: TaskMaturity = TaskMaturity.PREVIEW
    review_policy: str = "inspect_before_apply"
    required_capability_ids: tuple[str, ...] = ()
    optional_capability_ids: tuple[str, ...] = ()
    data_egress_ceiling: DataEgress = DataEgress.LOCAL_ONLY
    tags: tuple[str, ...] = ()
    documentation_ref: str = ""
    schema_version: str = TASK_CATALOG_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.task_id, field_name="task_id")
        _validate_semver(self.task_version, field_name="task_version")
        _validate_id(self.output_contract_id, field_name="output_contract_id")
        if not self.title.strip() or not self.summary.strip():
            raise ValueError("Task title and summary must not be empty.")
        if not self.cv_modes:
            raise ValueError(f"Task {self.task_id!r} must declare CV modes.")
        if not self.input_slots:
            raise ValueError(f"Task {self.task_id!r} must declare inputs.")
        if not self.recipe_ids:
            raise ValueError(f"Task {self.task_id!r} must reference recipes.")
        for item in (
            *self.recipe_ids,
            *self.required_capability_ids,
            *self.optional_capability_ids,
        ):
            _validate_id(item, field_name="task reference")
        if self.default_recipe_id not in self.recipe_ids:
            raise ValueError(
                f"Task {self.task_id!r} default recipe must be in recipe_ids."
            )
        object.__setattr__(
            self,
            "maturity",
            (
                self.maturity
                if isinstance(self.maturity, TaskMaturity)
                else TaskMaturity(str(self.maturity))
            ),
        )
        object.__setattr__(
            self,
            "data_egress_ceiling",
            (
                self.data_egress_ceiling
                if isinstance(self.data_egress_ceiling, DataEgress)
                else DataEgress(str(self.data_egress_ceiling))
            ),
        )

    @property
    def digest(self) -> str:
        payload = self.to_dict()
        normalized = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "task_version": self.task_version,
            "title": self.title,
            "summary": self.summary,
            "category": self.category,
            "cv_modes": list(self.cv_modes),
            "input_slots": [item.to_dict() for item in self.input_slots],
            "output_contract_id": self.output_contract_id,
            "recipe_ids": list(self.recipe_ids),
            "default_recipe_id": self.default_recipe_id,
            "maturity": self.maturity.value,
            "review_policy": self.review_policy,
            "required_capability_ids": list(self.required_capability_ids),
            "optional_capability_ids": list(self.optional_capability_ids),
            "data_egress_ceiling": self.data_egress_ceiling.value,
            "tags": list(self.tags),
            "documentation_ref": self.documentation_ref,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "TaskDefinition":
        return cls(
            schema_version=str(
                payload.get("schema_version")
                or TASK_CATALOG_SCHEMA_VERSION
            ),
            task_id=str(payload.get("task_id") or ""),
            task_version=str(payload.get("task_version") or ""),
            title=str(payload.get("title") or ""),
            summary=str(payload.get("summary") or ""),
            category=str(payload.get("category") or ""),
            cv_modes=tuple(
                str(item)
                for item in payload.get("cv_modes", ())
            ),
            input_slots=tuple(
                TaskInputSlot.from_dict(item)
                for item in payload.get("input_slots", ())
                if isinstance(item, Mapping)
            ),
            output_contract_id=str(
                payload.get("output_contract_id") or ""
            ),
            recipe_ids=tuple(
                str(item)
                for item in payload.get("recipe_ids", ())
            ),
            default_recipe_id=str(
                payload.get("default_recipe_id") or ""
            ),
            maturity=TaskMaturity(
                str(payload.get("maturity") or "preview")
            ),
            review_policy=str(
                payload.get("review_policy")
                or "inspect_before_apply"
            ),
            required_capability_ids=tuple(
                str(item)
                for item in payload.get(
                    "required_capability_ids",
                    (),
                )
            ),
            optional_capability_ids=tuple(
                str(item)
                for item in payload.get(
                    "optional_capability_ids",
                    (),
                )
            ),
            data_egress_ceiling=DataEgress(
                str(
                    payload.get("data_egress_ceiling")
                    or "local_only"
                )
            ),
            tags=tuple(
                str(item) for item in payload.get("tags", ())
            ),
            documentation_ref=str(
                payload.get("documentation_ref") or ""
            ),
        )


@dataclass(frozen=True, slots=True)
class RecipeStep:
    step_id: str
    step_type: str
    params: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True

    def __post_init__(self) -> None:
        _validate_id(self.step_id, field_name="step_id")
        _validate_id(self.step_type, field_name="step_type")
        object.__setattr__(self, "params", dict(self.params or {}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "step_type": self.step_type,
            "enabled": self.enabled,
            "params": dict(self.params),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RecipeStep":
        params = payload.get("params")
        return cls(
            step_id=str(payload.get("step_id") or ""),
            step_type=str(payload.get("step_type") or ""),
            enabled=bool(payload.get("enabled", True)),
            params=dict(params) if isinstance(params, Mapping) else {},
        )


@dataclass(frozen=True, slots=True)
class RecipeDefinition:
    recipe_id: str
    recipe_version: str
    title: str
    kind: RecipeKind
    support_state: RecipeSupport
    cv_modes: tuple[str, ...]
    source_kinds: tuple[SourceKind, ...]
    output_contract_id: str
    steps: tuple[RecipeStep, ...] = ()
    parameters: tuple[RecipeParameter, ...] = ()
    native_ref: Mapping[str, Any] = field(default_factory=dict)
    required_capability_ids: tuple[str, ...] = ()
    optional_capability_ids: tuple[str, ...] = ()
    data_egress: DataEgress = DataEgress.LOCAL_ONLY
    side_effects: tuple[str, ...] = ()
    review_policy: str = "inspect_before_apply"
    tuning_support: str = "none"
    performance_evidence: Mapping[str, Any] = field(
        default_factory=lambda: {"state": "not_evaluated"}
    )
    quality_evidence: Mapping[str, Any] = field(
        default_factory=lambda: {"state": "not_evaluated"}
    )
    schema_version: str = TASK_CATALOG_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.recipe_id, field_name="recipe_id")
        validate_parameter_definitions(self.parameters)
        _validate_semver(self.recipe_version, field_name="recipe_version")
        _validate_id(self.output_contract_id, field_name="output_contract_id")
        if not self.title.strip():
            raise ValueError("Recipe title must not be empty.")
        object.__setattr__(
            self,
            "kind",
            self.kind if isinstance(self.kind, RecipeKind) else RecipeKind(str(self.kind)),
        )
        object.__setattr__(
            self,
            "support_state",
            (
                self.support_state
                if isinstance(self.support_state, RecipeSupport)
                else RecipeSupport(str(self.support_state))
            ),
        )
        object.__setattr__(
            self,
            "data_egress",
            (
                self.data_egress
                if isinstance(self.data_egress, DataEgress)
                else DataEgress(str(self.data_egress))
            ),
        )
        object.__setattr__(
            self,
            "source_kinds",
            tuple(
                item if isinstance(item, SourceKind) else SourceKind(str(item))
                for item in self.source_kinds
            ),
        )
        object.__setattr__(self, "native_ref", dict(self.native_ref or {}))
        object.__setattr__(
            self,
            "performance_evidence",
            dict(self.performance_evidence or {"state": "not_evaluated"}),
        )
        object.__setattr__(
            self,
            "quality_evidence",
            dict(self.quality_evidence or {"state": "not_evaluated"}),
        )
        for item in (
            *self.required_capability_ids,
            *self.optional_capability_ids,
        ):
            _validate_id(item, field_name="recipe capability reference")
        if self.kind is RecipeKind.LINEAR_PIPELINE and not self.steps:
            raise ValueError(
                f"Linear recipe {self.recipe_id!r} must contain steps."
            )
        if self.kind is not RecipeKind.LINEAR_PIPELINE and not self.native_ref:
            raise ValueError(
                f"Recipe {self.recipe_id!r} must contain a kind-specific native_ref."
            )
        if self.tuning_support not in {
            "none",
            "heuristic",
            "vlm",
            "bounded_search",
        }:
            raise ValueError(
                f"Unsupported tuning support: {self.tuning_support!r}."
            )

    @property
    def digest(self) -> str:
        payload = self.to_dict()
        normalized = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "recipe_id": self.recipe_id,
            "recipe_version": self.recipe_version,
            "title": self.title,
            "kind": self.kind.value,
            "support_state": self.support_state.value,
            "cv_modes": list(self.cv_modes),
            "source_kinds": [item.value for item in self.source_kinds],
            "output_contract_id": self.output_contract_id,
            "steps": [item.to_dict() for item in self.steps],
            "parameters": [item.to_dict() for item in self.parameters],
            "native_ref": dict(self.native_ref),
            "required_capability_ids": list(self.required_capability_ids),
            "optional_capability_ids": list(self.optional_capability_ids),
            "data_egress": self.data_egress.value,
            "side_effects": list(self.side_effects),
            "review_policy": self.review_policy,
            "tuning_support": self.tuning_support,
            "performance_evidence": dict(self.performance_evidence),
            "quality_evidence": dict(self.quality_evidence),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RecipeDefinition":
        native_ref = payload.get("native_ref")
        performance = payload.get("performance_evidence")
        quality = payload.get("quality_evidence")
        parameters = payload.get("parameters", [])
        if not isinstance(parameters, list):
            raise ValueError("Recipe parameters must be an array.")
        return cls(
            schema_version=str(
                payload.get("schema_version")
                or TASK_CATALOG_SCHEMA_VERSION
            ),
            recipe_id=str(payload.get("recipe_id") or ""),
            parameters=tuple(RecipeParameter.from_dict(item) for item in parameters),
            recipe_version=str(payload.get("recipe_version") or ""),
            title=str(payload.get("title") or ""),
            kind=RecipeKind(str(payload.get("kind") or "")),
            support_state=RecipeSupport(
                str(payload.get("support_state") or "preview")
            ),
            cv_modes=tuple(
                str(item)
                for item in payload.get("cv_modes", ())
            ),
            source_kinds=tuple(
                SourceKind(str(item))
                for item in payload.get("source_kinds", ())
            ),
            output_contract_id=str(
                payload.get("output_contract_id") or ""
            ),
            steps=tuple(
                RecipeStep.from_dict(item)
                for item in payload.get("steps", ())
                if isinstance(item, Mapping)
            ),
            native_ref=(
                dict(native_ref)
                if isinstance(native_ref, Mapping)
                else {}
            ),
            required_capability_ids=tuple(
                str(item)
                for item in payload.get(
                    "required_capability_ids",
                    (),
                )
            ),
            optional_capability_ids=tuple(
                str(item)
                for item in payload.get(
                    "optional_capability_ids",
                    (),
                )
            ),
            data_egress=DataEgress(
                str(payload.get("data_egress") or "local_only")
            ),
            side_effects=tuple(
                str(item)
                for item in payload.get("side_effects", ())
            ),
            review_policy=str(
                payload.get("review_policy")
                or "inspect_before_apply"
            ),
            tuning_support=str(
                payload.get("tuning_support") or "none"
            ),
            performance_evidence=(
                dict(performance)
                if isinstance(performance, Mapping)
                else {"state": "not_evaluated"}
            ),
            quality_evidence=(
                dict(quality)
                if isinstance(quality, Mapping)
                else {"state": "not_evaluated"}
            ),
        )


def _validate_id(value: object, *, field_name: str) -> None:
    text = str(value or "").strip()
    if not text or _ID_PATTERN.fullmatch(text) is None:
        raise ValueError(
            f"{field_name} must use lowercase namespaced characters: {value!r}."
        )


def _validate_semver(value: object, *, field_name: str) -> None:
    text = str(value or "").strip()
    if _SEMVER_PATTERN.fullmatch(text) is None:
        raise ValueError(f"{field_name} must be semantic version text.")
