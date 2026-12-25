"""Versioned headless benchmark contracts and runner for Plan 40C."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import math
from typing import Any, Mapping, Protocol

from .contracts import (
    CVQualityAssessment,
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityEvidenceRef,
    CVQualityMetricObservation,
    CVQualityQualificationRecord,
)
from .issuance import issue_reviewed_quality_record
from .corpus import (
    CVQualityCorpusArtifactStatus,
    CVQualityCorpusArtifactVerification,
    CVQualityCorpusArtifactVerifier,
    CVQualityCorpusManifest,
    CVQualityCorpusReadResult,
    CVQualityCorpusReadStatus,
    CVQualityCorpusReader,
    normalize_quality_corpus_ref,
)
from .registry import (
    CVQualityEvaluationAvailability,
    CVQualityEvaluationSpec,
    CVQualityMetricRegistry,
    resolve_evaluation_spec,
)


CV_QUALITY_BENCHMARK_SCHEMA_VERSION = 1
CV_QUALITY_BENCHMARK_JSON_ROLE = "screph_cv_quality_benchmark_spec"
CV_QUALITY_BENCHMARK_MAX_BYTES = 64 * 1024
CV_QUALITY_BASELINE_SCHEMA_VERSION = 1
CV_QUALITY_BASELINE_JSON_ROLE = "screph_cv_quality_baseline_observation"
CV_QUALITY_BASELINE_MAX_BYTES = 64 * 1024


class CVQualityBenchmarkState(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class CVQualityBaselineStatus(str, Enum):
    """Observed baseline identity; approval remains a separate owner action."""

    OBSERVED_UNAPPROVED = "observed_unapproved"


class CVQualityBaselineComparisonStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _text(value: object, field_name: str, *, max_length: int = 1024) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _refs(
    values: object,
    field_name: str,
    *,
    max_items: int = 4096,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence.")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item")
            for item in tuple(values or ())
        )
    )
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > max_items:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _utc_timestamp(value: object, field_name: str) -> str:
    normalized = _text(value, field_name)
    try:
        parsed = datetime.fromisoformat(
            normalized.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError(
            f"{field_name} must be an ISO-8601 UTC timestamp."
        ) from exc
    if (
        parsed.tzinfo is None
        or parsed.utcoffset() != timezone.utc.utcoffset(parsed)
    ):
        raise ValueError(f"{field_name} must include the UTC offset.")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class CVQualityBenchmarkSpec:
    evaluation_spec: CVQualityEvaluationSpec
    corpus_manifest_ref: str
    case_refs: tuple[str, ...]
    annotation_revision_refs: tuple[str, ...]
    evaluator_ref: str
    deterministic_seed: int
    repeat_count: int = 1
    network_policy: str = "deny"
    benchmark_ref: str = ""
    schema_version: int = CV_QUALITY_BENCHMARK_SCHEMA_VERSION
    json_role: str = CV_QUALITY_BENCHMARK_JSON_ROLE

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version != CV_QUALITY_BENCHMARK_SCHEMA_VERSION
            or self.json_role != CV_QUALITY_BENCHMARK_JSON_ROLE
        ):
            raise ValueError("unsupported quality benchmark schema.")
        if not isinstance(self.evaluation_spec, CVQualityEvaluationSpec):
            raise TypeError(
                "evaluation_spec must be a CVQualityEvaluationSpec."
            )
        object.__setattr__(
            self,
            "corpus_manifest_ref",
            normalize_quality_corpus_ref(self.corpus_manifest_ref),
        )
        object.__setattr__(
            self,
            "case_refs",
            _refs(self.case_refs, "case_refs"),
        )
        object.__setattr__(
            self,
            "annotation_revision_refs",
            _refs(
                self.annotation_revision_refs,
                "annotation_revision_refs",
            ),
        )
        object.__setattr__(
            self,
            "evaluator_ref",
            _text(self.evaluator_ref, "evaluator_ref"),
        )
        if (
            isinstance(self.deterministic_seed, bool)
            or not isinstance(self.deterministic_seed, int)
            or self.deterministic_seed < 0
        ):
            raise ValueError("deterministic_seed must be a non-negative integer.")
        if (
            isinstance(self.repeat_count, bool)
            or not isinstance(self.repeat_count, int)
            or not 1 <= self.repeat_count <= 100
        ):
            raise ValueError("repeat_count must be in [1, 100].")
        policy = _text(
            self.network_policy,
            "network_policy",
            max_length=32,
        ).lower()
        if policy != "deny":
            raise ValueError(
                "current benchmark contract permits only network_policy=deny."
            )
        object.__setattr__(self, "network_policy", policy)
        expected_ref = (
            "cvqb:sha256:"
            + hashlib.sha256(
                _canonical_bytes(self._content_payload())
            ).hexdigest()
        )
        supplied_ref = str(self.benchmark_ref or "").strip().lower()
        if supplied_ref and supplied_ref != expected_ref:
            raise ValueError("quality benchmark digest mismatch.")
        object.__setattr__(self, "benchmark_ref", expected_ref)
        if len(_canonical_bytes(self.to_dict())) > CV_QUALITY_BENCHMARK_MAX_BYTES:
            raise ValueError("quality benchmark spec exceeds its byte budget.")

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "evaluation_spec": self.evaluation_spec.to_dict(),
            "corpus_manifest_ref": self.corpus_manifest_ref,
            "case_refs": list(self.case_refs),
            "annotation_revision_refs": list(
                self.annotation_revision_refs
            ),
            "evaluator_ref": self.evaluator_ref,
            "deterministic_seed": self.deterministic_seed,
            "repeat_count": self.repeat_count,
            "network_policy": self.network_policy,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "benchmark_ref": self.benchmark_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityBenchmarkSpec":
        if not isinstance(value, Mapping):
            raise TypeError("quality benchmark spec must be a mapping.")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "benchmark_ref",
            "evaluation_spec",
            "corpus_manifest_ref",
            "case_refs",
            "annotation_revision_refs",
            "evaluator_ref",
            "deterministic_seed",
            "repeat_count",
            "network_policy",
        }
        if set(payload) != expected:
            raise ValueError(
                "quality benchmark spec keys do not match its contract."
            )
        if not isinstance(payload["evaluation_spec"], Mapping):
            raise TypeError("evaluation_spec must be a mapping.")
        if not isinstance(payload["case_refs"], list) or not isinstance(
            payload["annotation_revision_refs"],
            list,
        ):
            raise TypeError("benchmark refs must be lists.")
        return cls(
            evaluation_spec=CVQualityEvaluationSpec.from_mapping(
                payload["evaluation_spec"]
            ),
            corpus_manifest_ref=payload["corpus_manifest_ref"],
            case_refs=tuple(payload["case_refs"]),
            annotation_revision_refs=tuple(
                payload["annotation_revision_refs"]
            ),
            evaluator_ref=payload["evaluator_ref"],
            deterministic_seed=payload["deterministic_seed"],
            repeat_count=payload["repeat_count"],
            network_policy=payload["network_policy"],
            benchmark_ref=payload["benchmark_ref"],
            schema_version=payload["schema_version"],
            json_role=payload["json_role"],
        )


@dataclass(frozen=True, slots=True)
class CVQualityMetricMeasurement:
    metric_ref: str
    dataset_revision_ref: str
    dataset_slice_ref: str
    value: float
    unit: str
    sample_count: int
    confidence_lower: float | None = None
    confidence_upper: float | None = None

    def __post_init__(self) -> None:
        for name in (
            "metric_ref",
            "dataset_revision_ref",
            "dataset_slice_ref",
            "unit",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        value = float(self.value)
        if not math.isfinite(value):
            raise ValueError("measurement value must be finite.")
        object.__setattr__(self, "value", value)
        if (
            isinstance(self.sample_count, bool)
            or not isinstance(self.sample_count, int)
            or self.sample_count <= 0
        ):
            raise ValueError("sample_count must be a positive integer.")
        if (self.confidence_lower is None) != (
            self.confidence_upper is None
        ):
            raise ValueError(
                "measurement confidence bounds must be supplied together."
            )
        if self.confidence_lower is not None:
            lower = float(self.confidence_lower)
            upper = float(self.confidence_upper)
            if (
                not math.isfinite(lower)
                or not math.isfinite(upper)
                or lower > value
                or value > upper
            ):
                raise ValueError(
                    "measurement confidence bounds must contain its value."
                )
            object.__setattr__(self, "confidence_lower", lower)
            object.__setattr__(self, "confidence_upper", upper)


@dataclass(frozen=True, slots=True)
class CVQualityBenchmarkEvaluationResult:
    state: CVQualityBenchmarkState
    measurements: tuple[CVQualityMetricMeasurement, ...] = ()
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        state = (
            self.state
            if isinstance(self.state, CVQualityBenchmarkState)
            else CVQualityBenchmarkState(str(self.state))
        )
        measurements = tuple(self.measurements or ())
        if any(
            not isinstance(item, CVQualityMetricMeasurement)
            for item in measurements
        ):
            raise TypeError("measurements must be typed measurements.")
        if len(measurements) > 64:
            raise ValueError("measurements exceed their bounded contract.")
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if len(issues) > 256:
            raise ValueError("issue_codes exceed their bounded contract.")
        if state is CVQualityBenchmarkState.COMPLETE and (
            not measurements or issues
        ):
            raise ValueError(
                "complete benchmark result needs measurements and no issues."
            )
        if state is CVQualityBenchmarkState.PARTIAL and not issues:
            raise ValueError("partial benchmark result needs issue_codes.")
        if state is CVQualityBenchmarkState.FAILED and (
            measurements or not issues
        ):
            raise ValueError(
                "failed benchmark result needs issues and no measurements."
            )
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "measurements", measurements)
        object.__setattr__(self, "issue_codes", issues)


@dataclass(frozen=True, slots=True)
class CVQualityBenchmarkBaseline:
    """One immutable, declared-environment metric observation.

    The contract is intentionally measurement-only.  It carries no threshold
    or decision and therefore cannot be mistaken for release qualification.
    """

    benchmark_ref: str
    capability_key: str
    evaluation_protocol_ref: str
    corpus_manifest_ref: str
    evaluator_ref: str
    metric_ref: str
    dataset_revision_ref: str
    dataset_slice_ref: str
    value: float
    unit: str
    sample_count: int
    environment_profile_ref: str
    code_identity_ref: str
    build_manifest_ref: str
    settings_snapshot_ref: str
    captured_at_utc: str
    status: CVQualityBaselineStatus = (
        CVQualityBaselineStatus.OBSERVED_UNAPPROVED
    )
    baseline_ref: str = ""
    schema_version: int = CV_QUALITY_BASELINE_SCHEMA_VERSION
    json_role: str = CV_QUALITY_BASELINE_JSON_ROLE

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version != CV_QUALITY_BASELINE_SCHEMA_VERSION
            or self.json_role != CV_QUALITY_BASELINE_JSON_ROLE
        ):
            raise ValueError("unsupported quality baseline schema.")
        for name in (
            "benchmark_ref",
            "capability_key",
            "evaluation_protocol_ref",
            "evaluator_ref",
            "metric_ref",
            "dataset_revision_ref",
            "dataset_slice_ref",
            "unit",
            "environment_profile_ref",
            "code_identity_ref",
            "build_manifest_ref",
            "settings_snapshot_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        object.__setattr__(
            self,
            "captured_at_utc",
            _utc_timestamp(self.captured_at_utc, "captured_at_utc"),
        )
        benchmark_ref = str(self.benchmark_ref).strip().lower()
        if (
            not benchmark_ref.startswith("cvqb:sha256:")
            or len(benchmark_ref) != len("cvqb:sha256:") + 64
            or any(
                character not in "0123456789abcdef"
                for character in benchmark_ref[len("cvqb:sha256:") :]
            )
        ):
            raise ValueError("benchmark_ref must be content-addressed.")
        object.__setattr__(self, "benchmark_ref", benchmark_ref)
        object.__setattr__(
            self,
            "corpus_manifest_ref",
            normalize_quality_corpus_ref(self.corpus_manifest_ref),
        )
        status = (
            self.status
            if isinstance(self.status, CVQualityBaselineStatus)
            else CVQualityBaselineStatus(str(self.status))
        )
        if status is not CVQualityBaselineStatus.OBSERVED_UNAPPROVED:
            raise ValueError("only unapproved baseline observations are allowed.")
        object.__setattr__(self, "status", status)
        value = float(self.value)
        if not math.isfinite(value):
            raise ValueError("baseline value must be finite.")
        object.__setattr__(self, "value", value)
        if (
            isinstance(self.sample_count, bool)
            or not isinstance(self.sample_count, int)
            or self.sample_count <= 0
        ):
            raise ValueError("baseline sample_count must be positive.")
        expected_ref = (
            "cvqbline:sha256:"
            + hashlib.sha256(
                _canonical_bytes(self._content_payload())
            ).hexdigest()
        )
        supplied_ref = str(self.baseline_ref or "").strip().lower()
        if supplied_ref and supplied_ref != expected_ref:
            raise ValueError("quality baseline digest mismatch.")
        object.__setattr__(self, "baseline_ref", expected_ref)
        if len(_canonical_bytes(self.to_dict())) > CV_QUALITY_BASELINE_MAX_BYTES:
            raise ValueError("quality baseline exceeds its byte budget.")

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "benchmark_ref": self.benchmark_ref,
            "capability_key": self.capability_key,
            "evaluation_protocol_ref": self.evaluation_protocol_ref,
            "corpus_manifest_ref": self.corpus_manifest_ref,
            "evaluator_ref": self.evaluator_ref,
            "metric_ref": self.metric_ref,
            "dataset_revision_ref": self.dataset_revision_ref,
            "dataset_slice_ref": self.dataset_slice_ref,
            "value": self.value,
            "unit": self.unit,
            "sample_count": self.sample_count,
            "environment_profile_ref": self.environment_profile_ref,
            "code_identity_ref": self.code_identity_ref,
            "build_manifest_ref": self.build_manifest_ref,
            "settings_snapshot_ref": self.settings_snapshot_ref,
            "captured_at_utc": self.captured_at_utc,
            "status": self.status.value,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "baseline_ref": self.baseline_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityBenchmarkBaseline":
        if not isinstance(value, Mapping):
            raise TypeError("quality baseline must be a mapping.")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "baseline_ref",
            "benchmark_ref",
            "capability_key",
            "evaluation_protocol_ref",
            "corpus_manifest_ref",
            "evaluator_ref",
            "metric_ref",
            "dataset_revision_ref",
            "dataset_slice_ref",
            "value",
            "unit",
            "sample_count",
            "environment_profile_ref",
            "code_identity_ref",
            "build_manifest_ref",
            "settings_snapshot_ref",
            "captured_at_utc",
            "status",
        }
        if set(payload) != expected:
            raise ValueError("quality baseline keys do not match its contract.")
        return cls(
            benchmark_ref=payload["benchmark_ref"],
            capability_key=payload["capability_key"],
            evaluation_protocol_ref=payload["evaluation_protocol_ref"],
            corpus_manifest_ref=payload["corpus_manifest_ref"],
            evaluator_ref=payload["evaluator_ref"],
            metric_ref=payload["metric_ref"],
            dataset_revision_ref=payload["dataset_revision_ref"],
            dataset_slice_ref=payload["dataset_slice_ref"],
            value=payload["value"],
            unit=payload["unit"],
            sample_count=payload["sample_count"],
            environment_profile_ref=payload["environment_profile_ref"],
            code_identity_ref=payload["code_identity_ref"],
            build_manifest_ref=payload["build_manifest_ref"],
            settings_snapshot_ref=payload["settings_snapshot_ref"],
            captured_at_utc=payload["captured_at_utc"],
            status=payload["status"],
            baseline_ref=payload["baseline_ref"],
            schema_version=payload["schema_version"],
            json_role=payload["json_role"],
        )


class CVQualityBaselineCaptureError(ValueError):
    """A measurement cannot be promoted to even an unapproved baseline."""

    def __init__(self, message: str, *, issue_codes: Iterable[str]) -> None:
        super().__init__(str(message or "").strip())
        self.issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(issue_codes or ())
                if str(item).strip()
            )
        )
        if not self.issue_codes:
            raise ValueError("baseline capture error requires issue_codes.")


@dataclass(frozen=True, slots=True)
class CVQualityBenchmarkBaselineComparison:
    status: CVQualityBaselineComparisonStatus
    baseline_ref: str
    metric_ref: str = ""
    unit: str = ""
    baseline_value: float | None = None
    candidate_value: float | None = None
    delta: float | None = None
    relative_delta: float | None = None
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVQualityBaselineComparisonStatus)
            else CVQualityBaselineComparisonStatus(str(self.status))
        )
        object.__setattr__(self, "status", status)
        object.__setattr__(
            self,
            "baseline_ref",
            _text(self.baseline_ref, "baseline_ref"),
        )
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if status is CVQualityBaselineComparisonStatus.AVAILABLE:
            if (
                issues
                or self.baseline_value is None
                or self.candidate_value is None
                or self.delta is None
            ):
                raise ValueError("available baseline comparison needs values.")
            for name in ("metric_ref", "unit"):
                object.__setattr__(
                    self,
                    name,
                    _text(getattr(self, name), name),
                )
            for name in ("baseline_value", "candidate_value", "delta"):
                number = float(getattr(self, name))
                if not math.isfinite(number):
                    raise ValueError("baseline comparison values must be finite.")
                object.__setattr__(self, name, number)
            if self.relative_delta is not None:
                relative = float(self.relative_delta)
                if not math.isfinite(relative):
                    raise ValueError("relative baseline delta must be finite.")
                object.__setattr__(self, "relative_delta", relative)
        elif not issues:
            raise ValueError("unavailable baseline comparison needs issues.")
        object.__setattr__(self, "issue_codes", issues)


def capture_quality_baseline(
    spec: CVQualityBenchmarkSpec,
    result: CVQualityBenchmarkEvaluationResult,
    *,
    environment_profile_ref: str,
    code_identity_ref: str,
    build_manifest_ref: str,
    settings_snapshot_ref: str,
    captured_at_utc: str,
    metric_registry: CVQualityMetricRegistry,
) -> CVQualityBenchmarkBaseline:
    """Capture one declared-environment observation without assigning a threshold."""

    if not isinstance(spec, CVQualityBenchmarkSpec):
        raise TypeError("spec must be a CVQualityBenchmarkSpec.")
    if not isinstance(result, CVQualityBenchmarkEvaluationResult):
        raise TypeError("result must be a typed benchmark result.")
    if not isinstance(metric_registry, CVQualityMetricRegistry):
        raise TypeError("metric_registry must be a CVQualityMetricRegistry.")
    if spec.evaluation_spec.threshold_profile_ref:
        raise CVQualityBaselineCaptureError(
            "baseline observation cannot carry a threshold.",
            issue_codes=("quality.baseline_threshold_forbidden",),
        )
    if result.state is not CVQualityBenchmarkState.COMPLETE:
        raise CVQualityBaselineCaptureError(
            "baseline requires a complete measurement.",
            issue_codes=("quality.baseline_measurement_unavailable",),
        )
    if len(result.measurements) != 1:
        raise CVQualityBaselineCaptureError(
            "baseline requires one aggregate metric.",
            issue_codes=("quality.baseline_measurement_contract_failed",),
        )
    measurement = result.measurements[0]
    definition = metric_registry.metric(measurement.metric_ref)
    if definition is None:
        raise CVQualityBaselineCaptureError(
            "baseline metric definition is unavailable.",
            issue_codes=("quality.metric_definition_unavailable",),
        )
    if (
        measurement.metric_ref != spec.evaluation_spec.metric_refs[0]
        or measurement.dataset_revision_ref
        not in spec.evaluation_spec.dataset_revision_refs
        or measurement.unit != definition.unit
    ):
        raise CVQualityBaselineCaptureError(
            "baseline measurement does not match its evaluation contract.",
            issue_codes=("quality.baseline_measurement_contract_failed",),
        )
    return CVQualityBenchmarkBaseline(
        benchmark_ref=spec.benchmark_ref,
        capability_key=spec.evaluation_spec.capability_key,
        evaluation_protocol_ref=spec.evaluation_spec.evaluation_protocol_ref,
        corpus_manifest_ref=spec.corpus_manifest_ref,
        evaluator_ref=spec.evaluator_ref,
        metric_ref=measurement.metric_ref,
        dataset_revision_ref=measurement.dataset_revision_ref,
        dataset_slice_ref=measurement.dataset_slice_ref,
        value=measurement.value,
        unit=measurement.unit,
        sample_count=measurement.sample_count,
        environment_profile_ref=environment_profile_ref,
        code_identity_ref=code_identity_ref,
        build_manifest_ref=build_manifest_ref,
        settings_snapshot_ref=settings_snapshot_ref,
        captured_at_utc=captured_at_utc,
    )


def compare_quality_baseline(
    baseline: CVQualityBenchmarkBaseline,
    spec: CVQualityBenchmarkSpec,
    result: CVQualityBenchmarkEvaluationResult,
    *,
    environment_profile_ref: str,
) -> CVQualityBenchmarkBaselineComparison:
    """Compare exact benchmark identities and expose delta without a verdict."""

    if not isinstance(baseline, CVQualityBenchmarkBaseline):
        raise TypeError("baseline must be a typed quality baseline.")
    if not isinstance(spec, CVQualityBenchmarkSpec):
        raise TypeError("spec must be a CVQualityBenchmarkSpec.")
    if not isinstance(result, CVQualityBenchmarkEvaluationResult):
        raise TypeError("result must be a typed benchmark result.")
    issues = []
    if baseline.benchmark_ref != spec.benchmark_ref:
        issues.append("quality.baseline_benchmark_mismatch")
    if baseline.environment_profile_ref != str(environment_profile_ref).strip():
        issues.append("quality.baseline_environment_mismatch")
    if result.state is not CVQualityBenchmarkState.COMPLETE:
        issues.append("quality.baseline_candidate_unavailable")
    if len(result.measurements) != 1:
        issues.append("quality.baseline_candidate_contract_failed")
    if issues:
        return CVQualityBenchmarkBaselineComparison(
            status=CVQualityBaselineComparisonStatus.UNAVAILABLE,
            baseline_ref=baseline.baseline_ref,
            issue_codes=tuple(issues),
        )
    candidate = result.measurements[0]
    if (
        candidate.metric_ref != baseline.metric_ref
        or candidate.dataset_revision_ref != baseline.dataset_revision_ref
        or candidate.unit != baseline.unit
    ):
        return CVQualityBenchmarkBaselineComparison(
            status=CVQualityBaselineComparisonStatus.UNAVAILABLE,
            baseline_ref=baseline.baseline_ref,
            issue_codes=("quality.baseline_metric_identity_mismatch",),
        )
    delta = candidate.value - baseline.value
    relative = (
        None
        if baseline.value == 0.0
        else delta / abs(baseline.value)
    )
    return CVQualityBenchmarkBaselineComparison(
        status=CVQualityBaselineComparisonStatus.AVAILABLE,
        baseline_ref=baseline.baseline_ref,
        metric_ref=baseline.metric_ref,
        unit=baseline.unit,
        baseline_value=baseline.value,
        candidate_value=candidate.value,
        delta=delta,
        relative_delta=relative,
    )


class CVQualityBenchmarkEvaluator(Protocol):
    def evaluate(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus: CVQualityCorpusManifest,
        evidence_refs: tuple[CVQualityEvidenceRef, ...],
    ) -> CVQualityBenchmarkEvaluationResult: ...


@dataclass(frozen=True, slots=True)
class CVQualityBenchmarkEvaluatorRegistration:
    evaluator_ref: str
    implementation_ref: str
    evaluator: CVQualityBenchmarkEvaluator
    deterministic: bool
    network_access: bool

    def __post_init__(self) -> None:
        for name in ("evaluator_ref", "implementation_ref"):
            normalized = str(getattr(self, name) or "").strip()
            if not normalized:
                raise ValueError(f"{name} is required.")
            object.__setattr__(self, name, normalized)
        if not callable(getattr(self.evaluator, "evaluate", None)):
            raise TypeError("evaluator must provide evaluate().")
        if not isinstance(self.deterministic, bool):
            raise TypeError("deterministic must be a boolean.")
        if not isinstance(self.network_access, bool):
            raise TypeError("network_access must be a boolean.")


@dataclass(frozen=True, slots=True)
class CVQualityBenchmarkEvaluatorRegistry:
    registrations: tuple[CVQualityBenchmarkEvaluatorRegistration, ...] = ()

    def __post_init__(self) -> None:
        registrations = tuple(self.registrations or ())
        if len(registrations) > 128:
            raise ValueError("evaluator registry exceeds its bounded contract.")
        if any(
            not isinstance(item, CVQualityBenchmarkEvaluatorRegistration)
            for item in registrations
        ):
            raise TypeError("registrations must be typed registrations.")
        refs = [item.evaluator_ref for item in registrations]
        if len(refs) != len(set(refs)):
            raise ValueError("evaluator registry contains duplicate refs.")
        object.__setattr__(self, "registrations", registrations)

    def resolve(
        self,
        evaluator_ref: str,
    ) -> CVQualityBenchmarkEvaluator | None:
        registration = self.resolve_registration(evaluator_ref)
        return registration.evaluator if registration is not None else None

    def resolve_registration(
        self,
        evaluator_ref: str,
    ) -> CVQualityBenchmarkEvaluatorRegistration | None:
        normalized = str(evaluator_ref or "").strip()
        return next(
            (
                item
                for item in self.registrations
                if item.evaluator_ref == normalized
            ),
            None,
        )

    def with_evaluator(
        self,
        evaluator: CVQualityBenchmarkEvaluator,
        *,
        evaluator_ref: str,
        implementation_ref: str,
        deterministic: bool,
        network_access: bool,
    ) -> "CVQualityBenchmarkEvaluatorRegistry":
        if self.resolve(evaluator_ref) is not None:
            raise ValueError(
                f"evaluator_ref already registered: {evaluator_ref}"
            )
        return CVQualityBenchmarkEvaluatorRegistry(
            registrations=(
                *self.registrations,
                CVQualityBenchmarkEvaluatorRegistration(
                    evaluator_ref=evaluator_ref,
                    implementation_ref=implementation_ref,
                    evaluator=evaluator,
                    deterministic=deterministic,
                    network_access=network_access,
                ),
            ),
        )


class CVQualityBenchmarkRunError(RuntimeError):
    def __init__(self, message: str, *, issue_codes: Iterable[str]) -> None:
        super().__init__(str(message or "").strip())
        self.issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(issue_codes or ())
                if str(item).strip()
            )
        )
        if not self.issue_codes:
            raise ValueError("benchmark run error requires issue_codes.")


class CVQualityBenchmarkRunner:
    """Headless runner over an injected evaluator; owns no corpus or store."""

    def __init__(
        self,
        registry: CVQualityMetricRegistry,
        evaluator_registry: CVQualityBenchmarkEvaluatorRegistry,
        corpus_reader: CVQualityCorpusReader,
        corpus_artifact_verifier: CVQualityCorpusArtifactVerifier,
        *,
        clock: Callable[[], str] | None = None,
    ) -> None:
        if not isinstance(registry, CVQualityMetricRegistry):
            raise TypeError("registry must be a CVQualityMetricRegistry.")
        if not isinstance(
            evaluator_registry,
            CVQualityBenchmarkEvaluatorRegistry,
        ):
            raise TypeError(
                "evaluator_registry must be a typed evaluator registry."
            )
        if corpus_reader is None or not callable(
            getattr(corpus_reader, "read_quality_corpus", None)
        ):
            raise TypeError("corpus_reader must provide read_quality_corpus().")
        if corpus_artifact_verifier is None or not callable(
            getattr(
                corpus_artifact_verifier,
                "verify_quality_corpus_artifact",
                None,
            )
        ):
            raise TypeError(
                "corpus_artifact_verifier must provide artifact verification."
            )
        self._registry = registry
        self._evaluator_registry = evaluator_registry
        self._corpus_reader = corpus_reader
        self._corpus_artifact_verifier = corpus_artifact_verifier
        self._clock = clock or self._default_clock

    @staticmethod
    def _default_clock() -> str:
        return datetime.now(timezone.utc).isoformat().replace(
            "+00:00",
            "Z",
        )

    def run(
        self,
        source_record: CVQualityQualificationRecord,
        spec: CVQualityBenchmarkSpec,
        *,
        valid_until_utc: str = "",
        code_identity_ref: str,
        build_manifest_ref: str,
        environment_profile_ref: str,
        model_manifest_refs: Iterable[str] = (),
        settings_snapshot_ref: str,
        reviewer_refs: Iterable[str],
    ) -> CVQualityQualificationRecord:
        if not isinstance(source_record, CVQualityQualificationRecord):
            raise TypeError(
                "source_record must be a CVQualityQualificationRecord."
            )
        if not isinstance(spec, CVQualityBenchmarkSpec):
            raise TypeError("spec must be a CVQualityBenchmarkSpec.")
        evaluation_spec = spec.evaluation_spec
        if source_record.capability_key != evaluation_spec.capability_key:
            raise CVQualityBenchmarkRunError(
                "benchmark capability does not match source evidence.",
                issue_codes=("quality.benchmark_capability_mismatch",),
            )
        resolution = resolve_evaluation_spec(
            evaluation_spec,
            self._registry,
        )
        if resolution.status is not CVQualityEvaluationAvailability.AVAILABLE:
            raise CVQualityBenchmarkRunError(
                resolution.message or "benchmark evaluation is unavailable.",
                issue_codes=resolution.issue_codes,
            )
        corpus = self._read_corpus(spec)
        registration = self._evaluator_registry.resolve_registration(
            spec.evaluator_ref
        )
        if registration is None:
            raise CVQualityBenchmarkRunError(
                "benchmark evaluator is not registered.",
                issue_codes=("quality.benchmark_evaluator_unavailable",),
            )
        if spec.network_policy == "deny" and registration.network_access:
            raise CVQualityBenchmarkRunError(
                "benchmark evaluator violates network deny policy.",
                issue_codes=("quality.benchmark_network_policy_violation",),
            )
        if not registration.deterministic:
            raise CVQualityBenchmarkRunError(
                "benchmark evaluator is not deterministic.",
                issue_codes=("quality.benchmark_evaluator_nondeterministic",),
            )
        try:
            result = registration.evaluator.evaluate(
                spec,
                corpus,
                source_record.assessment.evidence_refs,
            )
        except Exception:
            result = CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=("quality.benchmark_infrastructure_error",),
            )
        if not isinstance(result, CVQualityBenchmarkEvaluationResult):
            result = CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=("quality.benchmark_evaluator_contract_failed",),
            )
        assessment = self._assessment(
            source_record,
            spec,
            result,
            resolution.threshold_profile,
        )
        timestamp = self._clock()
        return issue_reviewed_quality_record(
            source_record,
            assessment,
            created_at_utc=timestamp,
            valid_from_utc=timestamp,
            valid_until_utc=valid_until_utc,
            code_identity_ref=code_identity_ref,
            build_manifest_ref=build_manifest_ref,
            environment_profile_ref=environment_profile_ref,
            model_manifest_refs=model_manifest_refs,
            settings_snapshot_ref=settings_snapshot_ref,
            executor_ref=spec.evaluator_ref,
            reviewer_refs=reviewer_refs,
            evaluation_spec=evaluation_spec,
            metric_registry=self._registry,
        )

    def measure(
        self,
        source_record: CVQualityQualificationRecord,
        spec: CVQualityBenchmarkSpec,
    ) -> CVQualityBenchmarkEvaluationResult:
        """Execute a registered benchmark as raw measurement-only evidence.

        This path intentionally does not resolve a threshold, compute a
        decision, issue a reviewed record, or promote a capability.  It is the
        bounded Plan 40C bridge from an existing typed evidence record to a
        deterministic evaluator result while metric thresholds remain
        owner-unassigned.
        """

        if not isinstance(source_record, CVQualityQualificationRecord):
            raise TypeError(
                "source_record must be a CVQualityQualificationRecord."
            )
        if not isinstance(spec, CVQualityBenchmarkSpec):
            raise TypeError("spec must be a CVQualityBenchmarkSpec.")
        evaluation_spec = spec.evaluation_spec
        if source_record.capability_key != evaluation_spec.capability_key:
            raise CVQualityBenchmarkRunError(
                "benchmark capability does not match source evidence.",
                issue_codes=("quality.benchmark_capability_mismatch",),
            )
        if evaluation_spec.threshold_profile_ref:
            raise CVQualityBenchmarkRunError(
                "measurement-only benchmark cannot carry a threshold.",
                issue_codes=("quality.measurement_only_threshold_forbidden",),
            )
        definitions = tuple(
            self._registry.metric(metric_ref)
            for metric_ref in evaluation_spec.metric_refs
        )
        if any(item is None for item in definitions):
            raise CVQualityBenchmarkRunError(
                "one or more benchmark metrics are not registered.",
                issue_codes=("quality.metric_definition_unavailable",),
            )
        corpus = self._read_corpus(spec)
        registration = self._evaluator_registry.resolve_registration(
            spec.evaluator_ref
        )
        if registration is None:
            raise CVQualityBenchmarkRunError(
                "benchmark evaluator is not registered.",
                issue_codes=("quality.benchmark_evaluator_unavailable",),
            )
        if spec.network_policy == "deny" and registration.network_access:
            raise CVQualityBenchmarkRunError(
                "benchmark evaluator violates network deny policy.",
                issue_codes=("quality.benchmark_network_policy_violation",),
            )
        if not registration.deterministic:
            raise CVQualityBenchmarkRunError(
                "benchmark evaluator is not deterministic.",
                issue_codes=("quality.benchmark_evaluator_nondeterministic",),
            )
        try:
            result = registration.evaluator.evaluate(
                spec,
                corpus,
                source_record.assessment.evidence_refs,
            )
        except Exception:
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=("quality.benchmark_infrastructure_error",),
            )
        if not isinstance(result, CVQualityBenchmarkEvaluationResult):
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=("quality.benchmark_evaluator_contract_failed",),
            )
        if result.state is CVQualityBenchmarkState.FAILED:
            return result
        measurements_by_ref = {
            item.metric_ref: item for item in result.measurements
        }
        if len(measurements_by_ref) != len(result.measurements):
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=(
                    "quality.benchmark_measurement_contract_failed",
                ),
            )
        expected_refs = set(evaluation_spec.metric_refs)
        if not set(measurements_by_ref).issubset(expected_refs):
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=(
                    "quality.benchmark_measurement_contract_failed",
                ),
            )
        if (
            result.state is CVQualityBenchmarkState.COMPLETE
            and set(measurements_by_ref) != expected_refs
        ):
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=(
                    "quality.benchmark_measurement_contract_failed",
                ),
            )
        definition_map = {
            item.metric_ref: item
            for item in definitions
            if item is not None
        }
        for measurement in result.measurements:
            definition = definition_map[measurement.metric_ref]
            if (
                measurement.dataset_revision_ref
                not in evaluation_spec.dataset_revision_refs
                or measurement.unit != definition.unit
            ):
                return CVQualityBenchmarkEvaluationResult(
                    state=CVQualityBenchmarkState.FAILED,
                    issue_codes=(
                        "quality.benchmark_measurement_contract_failed",
                    ),
                )
        return result

    def _read_corpus(
        self,
        spec: CVQualityBenchmarkSpec,
    ) -> CVQualityCorpusManifest:
        try:
            result = self._corpus_reader.read_quality_corpus(
                spec.corpus_manifest_ref
            )
        except Exception as exc:
            raise CVQualityBenchmarkRunError(
                f"quality corpus read failed ({exc}).",
                issue_codes=("quality.benchmark_corpus_reader_failed",),
            ) from exc
        if not isinstance(result, CVQualityCorpusReadResult):
            raise CVQualityBenchmarkRunError(
                "quality corpus reader returned an invalid result.",
                issue_codes=("quality.benchmark_corpus_reader_failed",),
            )
        if result.status is not CVQualityCorpusReadStatus.AVAILABLE:
            raise CVQualityBenchmarkRunError(
                "quality corpus is unavailable.",
                issue_codes=result.issue_codes,
            )
        corpus = result.manifest
        if not isinstance(corpus, CVQualityCorpusManifest):
            raise CVQualityBenchmarkRunError(
                "quality corpus reader returned no manifest.",
                issue_codes=("quality.benchmark_corpus_reader_failed",),
            )
        evaluation_spec = spec.evaluation_spec
        case_map = {item.case_ref: item for item in corpus.cases}
        selected = tuple(case_map.get(case_ref) for case_ref in spec.case_refs)
        if (
            corpus.dataset_revision_ref
            not in evaluation_spec.dataset_revision_refs
            or any(item is None for item in selected)
        ):
            raise CVQualityBenchmarkRunError(
                "benchmark corpus identity does not match its spec.",
                issue_codes=("quality.benchmark_corpus_identity_mismatch",),
            )
        annotation_refs = tuple(
            dict.fromkeys(
                item.annotation_revision_ref
                for item in selected
                if item is not None
            )
        )
        if annotation_refs != spec.annotation_revision_refs:
            raise CVQualityBenchmarkRunError(
                "benchmark annotation revisions do not match selected cases.",
                issue_codes=("quality.benchmark_annotation_identity_mismatch",),
            )
        self._verify_corpus_artifacts(spec, corpus)
        return corpus

    def _verify_corpus_artifacts(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus: CVQualityCorpusManifest,
    ) -> None:
        case_map = {item.case_ref: item for item in corpus.cases}
        requested = []
        for case_ref in spec.case_refs:
            case = case_map[case_ref]
            requested.extend(
                (
                    (case.source_artifact_ref, case.source_digest),
                    (
                        case.ground_truth_artifact_ref,
                        case.ground_truth_digest,
                    ),
                )
            )
        for artifact_ref, expected_digest in tuple(
            dict.fromkeys(requested)
        ):
            try:
                result = (
                    self._corpus_artifact_verifier
                    .verify_quality_corpus_artifact(
                        artifact_ref,
                        expected_digest,
                    )
                )
            except Exception as exc:
                raise CVQualityBenchmarkRunError(
                    f"corpus artifact verification failed ({exc}).",
                    issue_codes=(
                        "quality.benchmark_corpus_artifact_verifier_failed",
                    ),
                ) from exc
            if not isinstance(
                result,
                CVQualityCorpusArtifactVerification,
            ):
                raise CVQualityBenchmarkRunError(
                    "corpus artifact verifier returned an invalid result.",
                    issue_codes=(
                        "quality.benchmark_corpus_artifact_verifier_failed",
                    ),
                )
            if result.status is not CVQualityCorpusArtifactStatus.AVAILABLE:
                raise CVQualityBenchmarkRunError(
                    "corpus artifact is unavailable or invalid.",
                    issue_codes=result.issue_codes,
                )

    @staticmethod
    def _assessment(
        source_record: CVQualityQualificationRecord,
        spec: CVQualityBenchmarkSpec,
        result: CVQualityBenchmarkEvaluationResult,
        threshold_profile: object,
    ) -> CVQualityAssessment:
        evaluation_spec = spec.evaluation_spec
        if result.state is CVQualityBenchmarkState.FAILED:
            return CVQualityAssessment(
                evaluation_state=CVQualityEvaluationState.FAILED,
                decision=CVQualityDecision.NOT_EVALUATED,
                evidence_refs=source_record.assessment.evidence_refs,
                evaluation_protocol_ref=(
                    evaluation_spec.evaluation_protocol_ref
                ),
                dataset_revision_refs=(
                    evaluation_spec.dataset_revision_refs
                ),
                metric_definition_refs=evaluation_spec.metric_refs,
                threshold_profile_ref=(
                    evaluation_spec.threshold_profile_ref
                ),
                issue_codes=result.issue_codes,
            )
        try:
            profile = threshold_profile
            if profile is None or not callable(
                getattr(profile, "decision_for", None)
            ):
                raise ValueError("threshold profile is unavailable.")
            measurements_by_ref = {
                item.metric_ref: item for item in result.measurements
            }
            if len(measurements_by_ref) != len(result.measurements):
                raise ValueError("duplicate metric measurements.")
            expected_refs = set(evaluation_spec.metric_refs)
            if not set(measurements_by_ref).issubset(expected_refs):
                raise ValueError("unexpected metric measurement.")
            if (
                result.state is CVQualityBenchmarkState.COMPLETE
                and set(measurements_by_ref) != expected_refs
            ):
                raise ValueError("complete result lacks required measurements.")
            observations = []
            for metric_ref in evaluation_spec.metric_refs:
                measurement = measurements_by_ref.get(metric_ref)
                if measurement is None:
                    continue
                if (
                    measurement.dataset_revision_ref
                    not in evaluation_spec.dataset_revision_refs
                ):
                    raise ValueError("measurement dataset revision mismatch.")
                if measurement.unit != profile.unit:
                    raise ValueError("measurement unit mismatch.")
                decision = profile.decision_for(measurement.value)
                observations.append(
                    CVQualityMetricObservation(
                        metric_ref=measurement.metric_ref,
                        dataset_slice_ref=measurement.dataset_slice_ref,
                        threshold_ref=profile.threshold_ref,
                        value=measurement.value,
                        unit=measurement.unit,
                        sample_count=measurement.sample_count,
                        decision=decision,
                        confidence_lower=measurement.confidence_lower,
                        confidence_upper=measurement.confidence_upper,
                    )
                )
        except (TypeError, ValueError):
            return CVQualityAssessment(
                evaluation_state=CVQualityEvaluationState.FAILED,
                decision=CVQualityDecision.NOT_EVALUATED,
                evidence_refs=source_record.assessment.evidence_refs,
                evaluation_protocol_ref=(
                    evaluation_spec.evaluation_protocol_ref
                ),
                dataset_revision_refs=(
                    evaluation_spec.dataset_revision_refs
                ),
                metric_definition_refs=evaluation_spec.metric_refs,
                threshold_profile_ref=(
                    evaluation_spec.threshold_profile_ref
                ),
                issue_codes=(
                    "quality.benchmark_measurement_contract_failed",
                ),
            )
        decisions = tuple(item.decision for item in observations)
        aggregate = (
            CVQualityDecision.FAIL
            if CVQualityDecision.FAIL in decisions
            else (
                CVQualityDecision.WARN
                if CVQualityDecision.WARN in decisions
                else CVQualityDecision.PASS
            )
        )
        if result.state is CVQualityBenchmarkState.PARTIAL:
            state = CVQualityEvaluationState.PARTIAL
            decision = (
                aggregate
                if aggregate is not CVQualityDecision.PASS
                else CVQualityDecision.NOT_EVALUATED
            )
            issues = result.issue_codes
        else:
            state = CVQualityEvaluationState.COMPLETE
            decision = aggregate
            issues = ()
        return CVQualityAssessment(
            evaluation_state=state,
            decision=decision,
            evidence_refs=source_record.assessment.evidence_refs,
            metric_observations=tuple(observations),
            evaluation_protocol_ref=evaluation_spec.evaluation_protocol_ref,
            dataset_revision_refs=evaluation_spec.dataset_revision_refs,
            metric_definition_refs=evaluation_spec.metric_refs,
            threshold_profile_ref=evaluation_spec.threshold_profile_ref,
            issue_codes=issues,
        )


__all__ = [
    "CV_QUALITY_BENCHMARK_JSON_ROLE",
    "CV_QUALITY_BENCHMARK_MAX_BYTES",
    "CV_QUALITY_BENCHMARK_SCHEMA_VERSION",
    "CV_QUALITY_BASELINE_JSON_ROLE",
    "CV_QUALITY_BASELINE_MAX_BYTES",
    "CV_QUALITY_BASELINE_SCHEMA_VERSION",
    "CVQualityBaselineCaptureError",
    "CVQualityBaselineComparisonStatus",
    "CVQualityBaselineStatus",
    "CVQualityBenchmarkEvaluationResult",
    "CVQualityBenchmarkBaseline",
    "CVQualityBenchmarkBaselineComparison",
    "CVQualityBenchmarkEvaluator",
    "CVQualityBenchmarkEvaluatorRegistration",
    "CVQualityBenchmarkEvaluatorRegistry",
    "CVQualityBenchmarkRunError",
    "CVQualityBenchmarkRunner",
    "CVQualityBenchmarkSpec",
    "CVQualityBenchmarkState",
    "CVQualityMetricMeasurement",
    "capture_quality_baseline",
    "compare_quality_baseline",
]
