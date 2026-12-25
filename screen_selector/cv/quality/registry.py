"""Plan 40A metric and threshold contracts.

The registry is an in-memory composition contract. It deliberately has no
persistence or implicit defaults: an absent definition/profile is unavailable,
never an inferred pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Any, Mapping

from .contracts import (
    CVQualityAssessment,
    CVQualityDecision,
    CVQualityEvaluationState,
)


class CVQualityMetricDirection(str, Enum):
    LOWER_IS_BETTER = "lower_is_better"
    HIGHER_IS_BETTER = "higher_is_better"


class CVQualityEvaluationAvailability(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _required_text(value: object, field_name: str, *, max_length: int = 512) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _optional_text(
    value: object,
    field_name: str,
    *,
    max_length: int = 512,
) -> str:
    normalized = str(value or "").strip()
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _refs(values: object, field_name: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence.")
    normalized = tuple(
        dict.fromkeys(
            _required_text(item, f"{field_name} item", max_length=1024)
            for item in tuple(values or ())
        )
    )
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > 64:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _finite(value: object, field_name: str) -> float:
    normalized = float(value)
    if not math.isfinite(normalized):
        raise ValueError(f"{field_name} must be finite.")
    return normalized


@dataclass(frozen=True, slots=True)
class CVQualityMetricDefinition:
    metric_ref: str
    unit: str
    threshold_profile_ref: str
    direction: CVQualityMetricDirection
    definition_revision: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "metric_ref",
            _required_text(self.metric_ref, "metric_ref", max_length=256),
        )
        object.__setattr__(
            self,
            "unit",
            _required_text(self.unit, "unit", max_length=128),
        )
        object.__setattr__(
            self,
            "threshold_profile_ref",
            _optional_text(
                self.threshold_profile_ref,
                "threshold_profile_ref",
                max_length=256,
            ),
        )
        direction = (
            self.direction
            if isinstance(self.direction, CVQualityMetricDirection)
            else CVQualityMetricDirection(str(self.direction))
        )
        object.__setattr__(self, "direction", direction)
        object.__setattr__(
            self,
            "definition_revision",
            _required_text(
                self.definition_revision,
                "definition_revision",
                max_length=256,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_ref": self.metric_ref,
            "unit": self.unit,
            "threshold_profile_ref": self.threshold_profile_ref,
            "direction": self.direction.value,
            "definition_revision": self.definition_revision,
        }


@dataclass(frozen=True, slots=True)
class CVQualityThresholdProfile:
    threshold_ref: str
    metric_ref: str
    unit: str
    direction: CVQualityMetricDirection
    pass_limit: float
    warn_limit: float
    profile_revision: str

    def __post_init__(self) -> None:
        for name, max_length in (
            ("threshold_ref", 256),
            ("metric_ref", 256),
            ("unit", 128),
            ("profile_revision", 256),
        ):
            object.__setattr__(
                self,
                name,
                _required_text(
                    getattr(self, name),
                    name,
                    max_length=max_length,
                ),
            )
        direction = (
            self.direction
            if isinstance(self.direction, CVQualityMetricDirection)
            else CVQualityMetricDirection(str(self.direction))
        )
        pass_limit = _finite(self.pass_limit, "pass_limit")
        warn_limit = _finite(self.warn_limit, "warn_limit")
        if direction is CVQualityMetricDirection.LOWER_IS_BETTER:
            valid_order = pass_limit <= warn_limit
        else:
            valid_order = pass_limit >= warn_limit
        if not valid_order:
            raise ValueError(
                "threshold limits do not match the metric direction."
            )
        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "pass_limit", pass_limit)
        object.__setattr__(self, "warn_limit", warn_limit)

    def decision_for(self, value: float) -> CVQualityDecision:
        measured = _finite(value, "metric value")
        if self.direction is CVQualityMetricDirection.LOWER_IS_BETTER:
            if measured <= self.pass_limit:
                return CVQualityDecision.PASS
            if measured <= self.warn_limit:
                return CVQualityDecision.WARN
            return CVQualityDecision.FAIL
        if measured >= self.pass_limit:
            return CVQualityDecision.PASS
        if measured >= self.warn_limit:
            return CVQualityDecision.WARN
        return CVQualityDecision.FAIL

    def to_dict(self) -> dict[str, Any]:
        return {
            "threshold_ref": self.threshold_ref,
            "metric_ref": self.metric_ref,
            "unit": self.unit,
            "direction": self.direction.value,
            "pass_limit": self.pass_limit,
            "warn_limit": self.warn_limit,
            "profile_revision": self.profile_revision,
        }


@dataclass(frozen=True, slots=True)
class CVQualityEvaluationSpec:
    capability_key: str
    evaluation_protocol_ref: str
    dataset_revision_refs: tuple[str, ...]
    metric_refs: tuple[str, ...]
    threshold_profile_ref: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "capability_key",
            _required_text(self.capability_key, "capability_key"),
        )
        object.__setattr__(
            self,
            "evaluation_protocol_ref",
            _required_text(
                self.evaluation_protocol_ref,
                "evaluation_protocol_ref",
                max_length=256,
            ),
        )
        object.__setattr__(
            self,
            "dataset_revision_refs",
            _refs(self.dataset_revision_refs, "dataset_revision_refs"),
        )
        metric_refs = _refs(self.metric_refs, "metric_refs")
        if len(metric_refs) > 64:
            raise ValueError("metric_refs exceeds its bounded contract.")
        if len(metric_refs) != 1:
            raise ValueError(
                "current evaluation spec requires exactly one metric ref."
            )
        object.__setattr__(self, "metric_refs", metric_refs)
        object.__setattr__(
            self,
            "threshold_profile_ref",
            _optional_text(
                self.threshold_profile_ref,
                "threshold_profile_ref",
                max_length=256,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_key": self.capability_key,
            "evaluation_protocol_ref": self.evaluation_protocol_ref,
            "dataset_revision_refs": list(self.dataset_revision_refs),
            "metric_refs": list(self.metric_refs),
            "threshold_profile_ref": self.threshold_profile_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityEvaluationSpec":
        if not isinstance(value, Mapping):
            raise TypeError("evaluation spec must be a mapping.")
        payload = dict(value)
        expected = {
            "capability_key",
            "evaluation_protocol_ref",
            "dataset_revision_refs",
            "metric_refs",
            "threshold_profile_ref",
        }
        if set(payload) != expected:
            raise ValueError("evaluation spec keys do not match its contract.")
        datasets = payload["dataset_revision_refs"]
        metrics = payload["metric_refs"]
        if not isinstance(datasets, list) or not isinstance(metrics, list):
            raise TypeError("evaluation spec refs must be lists.")
        return cls(
            capability_key=payload["capability_key"],
            evaluation_protocol_ref=payload["evaluation_protocol_ref"],
            dataset_revision_refs=tuple(datasets),
            metric_refs=tuple(metrics),
            threshold_profile_ref=payload["threshold_profile_ref"],
        )


@dataclass(frozen=True, slots=True)
class CVQualityMetricRegistry:
    metric_definitions: tuple[CVQualityMetricDefinition, ...] = ()
    threshold_profiles: tuple[CVQualityThresholdProfile, ...] = ()

    def __post_init__(self) -> None:
        definitions = tuple(self.metric_definitions or ())
        profiles = tuple(self.threshold_profiles or ())
        if len(definitions) > 256 or len(profiles) > 256:
            raise ValueError("quality registry exceeds its bounded contract.")
        if any(
            not isinstance(item, CVQualityMetricDefinition)
            for item in definitions
        ):
            raise TypeError("metric_definitions must be typed definitions.")
        if any(
            not isinstance(item, CVQualityThresholdProfile)
            for item in profiles
        ):
            raise TypeError("threshold_profiles must be typed profiles.")
        if len({item.metric_ref for item in definitions}) != len(definitions):
            raise ValueError("quality registry contains duplicate metric refs.")
        if len({item.threshold_ref for item in profiles}) != len(profiles):
            raise ValueError(
                "quality registry contains duplicate threshold refs."
            )
        object.__setattr__(self, "metric_definitions", definitions)
        object.__setattr__(self, "threshold_profiles", profiles)

    def metric(self, metric_ref: str) -> CVQualityMetricDefinition | None:
        normalized = str(metric_ref or "").strip()
        return next(
            (item for item in self.metric_definitions if item.metric_ref == normalized),
            None,
        )

    def threshold(
        self,
        threshold_ref: str,
    ) -> CVQualityThresholdProfile | None:
        normalized = str(threshold_ref or "").strip()
        return next(
            (
                item
                for item in self.threshold_profiles
                if item.threshold_ref == normalized
            ),
            None,
        )

    def with_metric(
        self,
        definition: CVQualityMetricDefinition,
    ) -> "CVQualityMetricRegistry":
        if self.metric(definition.metric_ref) is not None:
            raise ValueError(f"metric_ref already registered: {definition.metric_ref}")
        return CVQualityMetricRegistry(
            metric_definitions=(*self.metric_definitions, definition),
            threshold_profiles=self.threshold_profiles,
        )

    def with_threshold(
        self,
        profile: CVQualityThresholdProfile,
    ) -> "CVQualityMetricRegistry":
        if self.threshold(profile.threshold_ref) is not None:
            raise ValueError(
                f"threshold_ref already registered: {profile.threshold_ref}"
            )
        return CVQualityMetricRegistry(
            metric_definitions=self.metric_definitions,
            threshold_profiles=(*self.threshold_profiles, profile),
        )


@dataclass(frozen=True, slots=True)
class CVQualityEvaluationResolution:
    status: CVQualityEvaluationAvailability
    spec: CVQualityEvaluationSpec
    metric_definitions: tuple[CVQualityMetricDefinition, ...] = ()
    threshold_profile: CVQualityThresholdProfile | None = None
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVQualityEvaluationAvailability)
            else CVQualityEvaluationAvailability(str(self.status))
        )
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if status is CVQualityEvaluationAvailability.AVAILABLE and (
            not self.metric_definitions
            or self.threshold_profile is None
            or issues
        ):
            raise ValueError(
                "available evaluation resolution needs complete typed refs."
            )
        if status is not CVQualityEvaluationAvailability.AVAILABLE and not issues:
            raise ValueError("unavailable evaluation resolution needs issues.")
        object.__setattr__(self, "status", status)
        object.__setattr__(
            self,
            "metric_definitions",
            tuple(self.metric_definitions or ()),
        )
        object.__setattr__(self, "issue_codes", issues)
        object.__setattr__(self, "message", str(self.message or "").strip())


class CVQualityEvaluationValidationError(ValueError):
    """An assessment does not satisfy its registered evaluation spec."""


def resolve_evaluation_spec(
    spec: CVQualityEvaluationSpec,
    registry: CVQualityMetricRegistry,
) -> CVQualityEvaluationResolution:
    if not isinstance(spec, CVQualityEvaluationSpec):
        raise TypeError("spec must be a CVQualityEvaluationSpec.")
    if not isinstance(registry, CVQualityMetricRegistry):
        raise TypeError("registry must be a CVQualityMetricRegistry.")
    definitions = tuple(
        registry.metric(metric_ref) for metric_ref in spec.metric_refs
    )
    if any(item is None for item in definitions):
        return CVQualityEvaluationResolution(
            status=CVQualityEvaluationAvailability.UNAVAILABLE,
            spec=spec,
            issue_codes=("quality.metric_definition_unavailable",),
            message="One or more metric definitions are not registered.",
        )
    typed_definitions = tuple(
        item for item in definitions if item is not None
    )
    if not spec.threshold_profile_ref:
        return CVQualityEvaluationResolution(
            status=CVQualityEvaluationAvailability.UNAVAILABLE,
            spec=spec,
            metric_definitions=typed_definitions,
            issue_codes=("quality.metric_threshold_unassigned",),
            message=(
                "Evaluation spec has no owner-assigned threshold profile."
            ),
        )
    if any(not item.threshold_profile_ref for item in typed_definitions):
        return CVQualityEvaluationResolution(
            status=CVQualityEvaluationAvailability.UNAVAILABLE,
            spec=spec,
            metric_definitions=typed_definitions,
            issue_codes=("quality.metric_threshold_unassigned",),
            message=(
                "One or more metric definitions have no owner-assigned "
                "threshold profile."
            ),
        )
    profile = registry.threshold(spec.threshold_profile_ref)
    if profile is None:
        return CVQualityEvaluationResolution(
            status=CVQualityEvaluationAvailability.UNAVAILABLE,
            spec=spec,
            metric_definitions=tuple(
                item for item in definitions if item is not None
            ),
            issue_codes=("quality.threshold_profile_unavailable",),
            message="Threshold profile is not registered.",
        )
    if any(
        item.threshold_profile_ref != profile.threshold_ref
        or item.unit != profile.unit
        or item.direction is not profile.direction
        or item.metric_ref != profile.metric_ref
        for item in typed_definitions
    ):
        return CVQualityEvaluationResolution(
            status=CVQualityEvaluationAvailability.FAILED,
            spec=spec,
            metric_definitions=typed_definitions,
            threshold_profile=profile,
            issue_codes=("quality.threshold_contract_mismatch",),
            message="Metric and threshold contracts disagree.",
        )
    return CVQualityEvaluationResolution(
        status=CVQualityEvaluationAvailability.AVAILABLE,
        spec=spec,
        metric_definitions=typed_definitions,
        threshold_profile=profile,
        message="Evaluation spec is fully resolved.",
    )


def validate_quality_assessment(
    assessment: CVQualityAssessment,
    *,
    capability_key: str,
    spec: CVQualityEvaluationSpec,
    registry: CVQualityMetricRegistry,
) -> None:
    if not isinstance(assessment, CVQualityAssessment):
        raise TypeError("assessment must be a CVQualityAssessment.")
    resolution = resolve_evaluation_spec(spec, registry)
    if resolution.status is not CVQualityEvaluationAvailability.AVAILABLE:
        raise CVQualityEvaluationValidationError(
            resolution.message
            or ", ".join(resolution.issue_codes)
        )
    if str(capability_key or "").strip() != spec.capability_key:
        raise CVQualityEvaluationValidationError(
            "assessment capability_key does not match evaluation spec"
        )
    if assessment.evaluation_protocol_ref != spec.evaluation_protocol_ref:
        raise CVQualityEvaluationValidationError(
            "assessment evaluation protocol does not match evaluation spec"
        )
    if assessment.dataset_revision_refs != spec.dataset_revision_refs:
        raise CVQualityEvaluationValidationError(
            "assessment dataset revisions do not match evaluation spec"
        )
    if assessment.metric_definition_refs != spec.metric_refs:
        raise CVQualityEvaluationValidationError(
            "assessment metric definitions do not match evaluation spec"
        )
    if assessment.threshold_profile_ref != spec.threshold_profile_ref:
        raise CVQualityEvaluationValidationError(
            "assessment threshold profile does not match evaluation spec"
        )
    if assessment.evaluation_state is CVQualityEvaluationState.FAILED:
        return
    observations = tuple(assessment.metric_observations)
    observed_refs = tuple(item.metric_ref for item in observations)
    if len(observed_refs) != len(set(observed_refs)):
        raise CVQualityEvaluationValidationError(
            "assessment contains duplicate metric observations"
        )
    expected_refs = set(spec.metric_refs)
    if not set(observed_refs).issubset(expected_refs):
        raise CVQualityEvaluationValidationError(
            "assessment contains an unregistered metric observation"
        )
    if (
        assessment.evaluation_state is CVQualityEvaluationState.COMPLETE
        and set(observed_refs) != expected_refs
    ):
        raise CVQualityEvaluationValidationError(
            "complete assessment must cover every registered metric"
        )
    decisions: list[CVQualityDecision] = []
    profile = resolution.threshold_profile
    assert profile is not None
    definitions = {
        item.metric_ref: item for item in resolution.metric_definitions
    }
    for observation in observations:
        definition = definitions[observation.metric_ref]
        if observation.unit != definition.unit:
            raise CVQualityEvaluationValidationError(
                "metric observation unit does not match its definition"
            )
        if observation.threshold_ref != profile.threshold_ref:
            raise CVQualityEvaluationValidationError(
                "metric observation threshold does not match its profile"
            )
        expected_decision = profile.decision_for(observation.value)
        if observation.decision is not expected_decision:
            raise CVQualityEvaluationValidationError(
                "metric observation decision disagrees with its threshold"
            )
        decisions.append(expected_decision)
    if assessment.evaluation_state is CVQualityEvaluationState.COMPLETE:
        aggregate = (
            CVQualityDecision.FAIL
            if CVQualityDecision.FAIL in decisions
            else (
                CVQualityDecision.WARN
                if CVQualityDecision.WARN in decisions
                else CVQualityDecision.PASS
            )
        )
        if assessment.decision is not aggregate:
            raise CVQualityEvaluationValidationError(
                "assessment decision does not match registered thresholds"
            )


__all__ = [
    "CVQualityEvaluationAvailability",
    "CVQualityEvaluationResolution",
    "CVQualityEvaluationSpec",
    "CVQualityEvaluationValidationError",
    "CVQualityMetricDefinition",
    "CVQualityMetricDirection",
    "CVQualityMetricRegistry",
    "CVQualityThresholdProfile",
    "resolve_evaluation_spec",
    "validate_quality_assessment",
]
