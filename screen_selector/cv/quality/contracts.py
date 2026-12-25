"""Qt-free Plan 40 quality record contracts.

The contract deliberately separates three questions:

* whether evaluation ran completely;
* what decision the evaluated metrics support;
* whether an immutable record is current at a requested instant.

An available record is therefore never treated as an implicit passing record.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import math
import re
from typing import Any, Mapping, Protocol


CV_QUALITY_QUALIFICATION_SCHEMA_VERSION = 2
_CV_QUALITY_QUALIFICATION_LEGACY_SCHEMA_VERSION = 1
CV_QUALITY_QUALIFICATION_JSON_ROLE = (
    "screph_cv_quality_qualification_record"
)
CV_QUALITY_QUALIFICATION_MAX_BYTES = 512 * 1024

_SHA256_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_RECORD_REF_RE = re.compile(r"cvq:sha256:[0-9a-f]{64}\Z")
_ENVIRONMENT_QUALIFICATION_REF_RE = re.compile(
    r"cvpeq:sha256:[0-9a-f]{64}\Z"
)
_ISSUE_CODE_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}\Z")
_MAX_EVIDENCE_REFS = 16
_MAX_METRIC_OBSERVATIONS = 4096
_MAX_REF_ITEMS = 256


class CVQualityEvaluationState(str, Enum):
    NOT_EVALUATED = "not_evaluated"
    PARTIAL = "partial"
    COMPLETE = "complete"
    FAILED = "failed"


class CVQualityDecision(str, Enum):
    NOT_EVALUATED = "not_evaluated"
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"


class CVQualityValidityState(str, Enum):
    NOT_YET_VALID = "not_yet_valid"
    CURRENT = "current"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class CVQualityRecordReadStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _text(
    value: object,
    field_name: str,
    *,
    required: bool = True,
    max_length: int = 2048,
) -> str:
    normalized = str(value or "").strip()
    if required and not normalized:
        raise ValueError(f"{field_name} is required")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract")
    return normalized


def _strict_int(
    value: object,
    field_name: str,
    *,
    minimum: int = 0,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an integer")
    if value < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}")
    return value


def _digest(value: object, field_name: str) -> str:
    normalized = _text(value, field_name).lower()
    if not _SHA256_RE.fullmatch(normalized):
        raise ValueError(
            f"{field_name} must use canonical sha256:<64 lowercase hex>"
        )
    return normalized


def _optional_record_ref(value: object, field_name: str) -> str:
    normalized = _text(value, field_name, required=False)
    if normalized and not _RECORD_REF_RE.fullmatch(normalized):
        raise ValueError(
            f"{field_name} must use canonical cvq:sha256:<64 lowercase hex>"
        )
    return normalized


def _optional_environment_qualification_ref(
    value: object,
    field_name: str,
) -> str:
    normalized = _text(value, field_name, required=False).lower()
    if (
        normalized
        and not _ENVIRONMENT_QUALIFICATION_REF_RE.fullmatch(normalized)
    ):
        raise ValueError(
            f"{field_name} must use canonical "
            "cvpeq:sha256:<64 lowercase hex>"
        )
    return normalized


def normalize_quality_record_ref(value: object) -> str:
    """Validate one public content-addressed Plan 40 record reference."""

    normalized = _optional_record_ref(value, "record_ref")
    if not normalized:
        raise ValueError("record_ref is required")
    return normalized


def _utc_timestamp(
    value: object,
    field_name: str,
    *,
    required: bool = True,
) -> str:
    normalized = _text(value, field_name, required=required)
    if not normalized:
        return ""
    try:
        parsed = datetime.fromisoformat(
            normalized.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError(
            f"{field_name} must be an ISO-8601 UTC timestamp"
        ) from exc
    if (
        parsed.tzinfo is None
        or parsed.utcoffset() != timezone.utc.utcoffset(parsed)
    ):
        raise ValueError(f"{field_name} must include the UTC offset")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc(value: object, field_name: str) -> datetime:
    return datetime.fromisoformat(
        _utc_timestamp(value, field_name).replace("Z", "+00:00")
    )


def _refs(
    values: object,
    field_name: str,
    *,
    required: bool = False,
    max_items: int = _MAX_REF_ITEMS,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(
        values, (list, tuple)
    ):
        raise TypeError(f"{field_name} must be a list or tuple")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item")
            for item in values
        )
    )
    if required and not normalized:
        raise ValueError(f"{field_name} must not be empty")
    if len(normalized) > max_items:
        raise ValueError(f"{field_name} exceeds its bounded contract")
    return normalized


def _issue_codes(
    values: object,
    field_name: str = "issue_codes",
) -> tuple[str, ...]:
    normalized = _refs(values, field_name, max_items=256)
    for item in normalized:
        if not _ISSUE_CODE_RE.fullmatch(item):
            raise ValueError(
                f"{field_name} must contain machine-readable issue codes"
            )
    return normalized


def _strict_mapping(
    value: object,
    *,
    field_name: str,
    expected: set[str],
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a mapping")
    data = dict(value)
    unknown = set(data) - expected
    missing = expected - set(data)
    if unknown:
        raise ValueError(
            f"{field_name} has unexpected fields: {sorted(unknown)}"
        )
    if missing:
        raise ValueError(
            f"{field_name} has missing fields: {sorted(missing)}"
        )
    return data


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _content_digest(value: object) -> str:
    return hashlib.sha256(_canonical_json_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class CVQualityMetricObservation:
    metric_ref: str
    dataset_slice_ref: str
    threshold_ref: str
    value: float
    unit: str
    sample_count: int
    decision: CVQualityDecision
    confidence_lower: float | None = None
    confidence_upper: float | None = None

    def __post_init__(self) -> None:
        for name in (
            "metric_ref",
            "dataset_slice_ref",
            "threshold_ref",
            "unit",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        value = float(self.value)
        if not math.isfinite(value):
            raise ValueError("metric value must be finite")
        object.__setattr__(self, "value", value)
        object.__setattr__(
            self,
            "sample_count",
            _strict_int(self.sample_count, "sample_count", minimum=1),
        )
        decision = (
            self.decision
            if isinstance(self.decision, CVQualityDecision)
            else CVQualityDecision(str(self.decision))
        )
        if decision is CVQualityDecision.NOT_EVALUATED:
            raise ValueError(
                "a metric observation cannot imply not_evaluated"
            )
        object.__setattr__(self, "decision", decision)
        bounds = (self.confidence_lower, self.confidence_upper)
        if (bounds[0] is None) != (bounds[1] is None):
            raise ValueError(
                "metric confidence bounds must be supplied together"
            )
        if bounds[0] is not None:
            lower = float(bounds[0])
            upper = float(bounds[1])
            if (
                not math.isfinite(lower)
                or not math.isfinite(upper)
                or lower > value
                or value > upper
            ):
                raise ValueError(
                    "metric confidence bounds must be finite and contain value"
                )
            object.__setattr__(self, "confidence_lower", lower)
            object.__setattr__(self, "confidence_upper", upper)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_ref": self.metric_ref,
            "dataset_slice_ref": self.dataset_slice_ref,
            "threshold_ref": self.threshold_ref,
            "value": self.value,
            "unit": self.unit,
            "sample_count": self.sample_count,
            "decision": self.decision.value,
            "confidence_lower": self.confidence_lower,
            "confidence_upper": self.confidence_upper,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityMetricObservation":
        data = _strict_mapping(
            value,
            field_name="CVQualityMetricObservation",
            expected={
                "metric_ref",
                "dataset_slice_ref",
                "threshold_ref",
                "value",
                "unit",
                "sample_count",
                "decision",
                "confidence_lower",
                "confidence_upper",
            },
        )
        return cls(**data)


@dataclass(frozen=True, slots=True)
class CVQualityEvidenceRef:
    """Bounded identity extracted from evidence; never the raw observations."""

    artifact_kind: str
    artifact_ref: str
    content_digest: str
    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    run_id: str
    processor_id: str
    implementation_id: str
    runtime_id: str
    input_snapshot_hash: str
    config_hash: str
    recipe_hash: str
    selection_kind: str
    start_frame: int
    end_frame: int
    anchor_frame: int
    output_kind: str
    output_schema_version: str
    output_schema_digest: str
    alignment: str
    coordinate_space: str
    clock_domain: str
    view_kind: str
    typed_presentation_digest: str
    observation_digest: str
    observation_count: int

    def __post_init__(self) -> None:
        for name in (
            "artifact_kind",
            "artifact_ref",
            "project_ref",
            "timeline_id",
            "run_id",
            "processor_id",
            "implementation_id",
            "runtime_id",
            "output_kind",
            "output_schema_version",
            "alignment",
            "coordinate_space",
            "clock_domain",
            "view_kind",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        for name in (
            "content_digest",
            "input_snapshot_hash",
            "config_hash",
            "recipe_hash",
            "output_schema_digest",
            "typed_presentation_digest",
            "observation_digest",
        ):
            object.__setattr__(
                self,
                name,
                _digest(getattr(self, name), name),
            )
        expected_artifact_ref = (
            f"temporal-evidence:{self.content_digest}"
        )
        if (
            self.artifact_kind != "typed_temporal_result_evidence"
            or self.artifact_ref != expected_artifact_ref
        ):
            raise ValueError(
                "temporal evidence kind/ref/content identity mismatch"
            )
        object.__setattr__(
            self,
            "project_revision",
            _strict_int(self.project_revision, "project_revision"),
        )
        object.__setattr__(
            self,
            "timeline_revision",
            _strict_int(self.timeline_revision, "timeline_revision"),
        )
        for name in ("start_frame", "end_frame", "anchor_frame"):
            object.__setattr__(
                self,
                name,
                _strict_int(getattr(self, name), name),
            )
        if (
            self.end_frame < self.start_frame
            or not self.start_frame <= self.anchor_frame <= self.end_frame
        ):
            raise ValueError("quality evidence selection bounds are invalid")
        selection_kind = _text(
            self.selection_kind,
            "selection_kind",
            max_length=32,
        )
        if selection_kind not in {"pair", "window"}:
            raise ValueError(
                "quality evidence selection must be pair or window"
            )
        if (
            selection_kind == "pair"
            and self.start_frame == self.end_frame
        ):
            raise ValueError(
                "quality evidence pair requires two distinct frames"
            )
        if self.alignment != selection_kind:
            raise ValueError(
                "quality evidence selection/output alignment mismatch"
            )
        object.__setattr__(self, "selection_kind", selection_kind)
        object.__setattr__(
            self,
            "observation_count",
            _strict_int(
                self.observation_count,
                "observation_count",
                minimum=1,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            name: getattr(self, name)
            for name in _EVIDENCE_REF_FIELDS
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityEvidenceRef":
        data = _strict_mapping(
            value,
            field_name="CVQualityEvidenceRef",
            expected=set(_EVIDENCE_REF_FIELDS),
        )
        return cls(**data)


_EVIDENCE_REF_FIELDS = (
    "artifact_kind",
    "artifact_ref",
    "content_digest",
    "project_ref",
    "project_revision",
    "timeline_id",
    "timeline_revision",
    "run_id",
    "processor_id",
    "implementation_id",
    "runtime_id",
    "input_snapshot_hash",
    "config_hash",
    "recipe_hash",
    "selection_kind",
    "start_frame",
    "end_frame",
    "anchor_frame",
    "output_kind",
    "output_schema_version",
    "output_schema_digest",
    "alignment",
    "coordinate_space",
    "clock_domain",
    "view_kind",
    "typed_presentation_digest",
    "observation_digest",
    "observation_count",
)


@dataclass(frozen=True, slots=True)
class CVQualityAssessment:
    evaluation_state: CVQualityEvaluationState
    decision: CVQualityDecision
    evidence_refs: tuple[CVQualityEvidenceRef, ...]
    metric_observations: tuple[CVQualityMetricObservation, ...] = ()
    evaluation_protocol_ref: str = ""
    dataset_revision_refs: tuple[str, ...] = ()
    metric_definition_refs: tuple[str, ...] = ()
    threshold_profile_ref: str = ""
    issue_codes: tuple[str, ...] = ()
    waiver_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        state = (
            self.evaluation_state
            if isinstance(
                self.evaluation_state,
                CVQualityEvaluationState,
            )
            else CVQualityEvaluationState(str(self.evaluation_state))
        )
        decision = (
            self.decision
            if isinstance(self.decision, CVQualityDecision)
            else CVQualityDecision(str(self.decision))
        )
        evidence_refs = tuple(self.evidence_refs or ())
        if (
            not evidence_refs
            or len(evidence_refs) > _MAX_EVIDENCE_REFS
            or any(
                not isinstance(item, CVQualityEvidenceRef)
                for item in evidence_refs
            )
        ):
            raise ValueError(
                "quality assessment requires a bounded typed evidence set"
            )
        artifact_refs = tuple(
            item.artifact_ref for item in evidence_refs
        )
        if len(artifact_refs) != len(set(artifact_refs)):
            raise ValueError(
                "quality assessment contains duplicate evidence refs"
            )
        observations = tuple(self.metric_observations or ())
        if (
            len(observations) > _MAX_METRIC_OBSERVATIONS
            or any(
                not isinstance(item, CVQualityMetricObservation)
                for item in observations
            )
        ):
            raise ValueError(
                "quality assessment metric observations are invalid"
            )
        protocol_ref = _text(
            self.evaluation_protocol_ref,
            "evaluation_protocol_ref",
            required=False,
        )
        dataset_refs = _refs(
            self.dataset_revision_refs,
            "dataset_revision_refs",
        )
        metric_refs = _refs(
            self.metric_definition_refs,
            "metric_definition_refs",
        )
        threshold_ref = _text(
            self.threshold_profile_ref,
            "threshold_profile_ref",
            required=False,
        )
        issues = _issue_codes(self.issue_codes)
        waivers = _refs(self.waiver_refs, "waiver_refs")
        has_evaluation_contract = bool(
            protocol_ref
            and dataset_refs
            and metric_refs
            and threshold_ref
        )

        if state is CVQualityEvaluationState.COMPLETE:
            if (
                decision is CVQualityDecision.NOT_EVALUATED
                or not observations
                or not has_evaluation_contract
            ):
                raise ValueError(
                    "complete quality evaluation requires a decision, "
                    "metric observations, and exact evaluation refs"
                )
        elif state is CVQualityEvaluationState.PARTIAL:
            if decision is CVQualityDecision.PASS or not issues:
                raise ValueError(
                    "partial quality evaluation cannot pass and needs issues"
                )
            if (
                decision is not CVQualityDecision.NOT_EVALUATED
                and not observations
            ):
                raise ValueError(
                    "partial quality verdict requires metric observations"
                )
            if observations and not has_evaluation_contract:
                raise ValueError(
                    "partial metric observations require exact evaluation refs"
                )
        elif state is CVQualityEvaluationState.FAILED:
            if (
                decision is not CVQualityDecision.NOT_EVALUATED
                or observations
                or not issues
            ):
                raise ValueError(
                    "failed evaluation cannot imply a quality verdict"
                )
        elif (
            decision is not CVQualityDecision.NOT_EVALUATED
            or observations
            or not issues
        ):
            raise ValueError(
                "not_evaluated assessment cannot imply metric evidence "
                "or a verdict"
            )

        object.__setattr__(self, "evaluation_state", state)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "evidence_refs", evidence_refs)
        object.__setattr__(self, "metric_observations", observations)
        object.__setattr__(
            self,
            "evaluation_protocol_ref",
            protocol_ref,
        )
        object.__setattr__(
            self,
            "dataset_revision_refs",
            dataset_refs,
        )
        object.__setattr__(
            self,
            "metric_definition_refs",
            metric_refs,
        )
        object.__setattr__(
            self,
            "threshold_profile_ref",
            threshold_ref,
        )
        object.__setattr__(self, "issue_codes", issues)
        object.__setattr__(self, "waiver_refs", waivers)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evaluation_state": self.evaluation_state.value,
            "decision": self.decision.value,
            "evidence_refs": [
                item.to_dict() for item in self.evidence_refs
            ],
            "metric_observations": [
                item.to_dict() for item in self.metric_observations
            ],
            "evaluation_protocol_ref": self.evaluation_protocol_ref,
            "dataset_revision_refs": list(self.dataset_revision_refs),
            "metric_definition_refs": list(
                self.metric_definition_refs
            ),
            "threshold_profile_ref": self.threshold_profile_ref,
            "issue_codes": list(self.issue_codes),
            "waiver_refs": list(self.waiver_refs),
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityAssessment":
        data = _strict_mapping(
            value,
            field_name="CVQualityAssessment",
            expected={
                "evaluation_state",
                "decision",
                "evidence_refs",
                "metric_observations",
                "evaluation_protocol_ref",
                "dataset_revision_refs",
                "metric_definition_refs",
                "threshold_profile_ref",
                "issue_codes",
                "waiver_refs",
            },
        )
        raw_evidence = data["evidence_refs"]
        raw_observations = data["metric_observations"]
        if not isinstance(raw_evidence, list):
            raise TypeError("evidence_refs must be a list")
        if not isinstance(raw_observations, list):
            raise TypeError("metric_observations must be a list")
        return cls(
            evaluation_state=data["evaluation_state"],
            decision=data["decision"],
            evidence_refs=tuple(
                CVQualityEvidenceRef.from_mapping(item)
                for item in raw_evidence
            ),
            metric_observations=tuple(
                CVQualityMetricObservation.from_mapping(item)
                for item in raw_observations
            ),
            evaluation_protocol_ref=data["evaluation_protocol_ref"],
            dataset_revision_refs=data["dataset_revision_refs"],
            metric_definition_refs=data["metric_definition_refs"],
            threshold_profile_ref=data["threshold_profile_ref"],
            issue_codes=data["issue_codes"],
            waiver_refs=data["waiver_refs"],
        )


@dataclass(frozen=True, slots=True)
class CVQualityQualificationRecord:
    capability_key: str
    assessment: CVQualityAssessment
    created_at_utc: str
    valid_from_utc: str
    valid_until_utc: str = ""
    code_identity_ref: str = ""
    build_manifest_ref: str = ""
    environment_profile_ref: str = ""
    environment_qualification_ref: str = ""
    model_manifest_refs: tuple[str, ...] = ()
    settings_snapshot_ref: str = ""
    executor_ref: str = ""
    reviewer_refs: tuple[str, ...] = ()
    supersedes_record_ref: str = ""
    record_ref: str = ""
    schema_version: int = CV_QUALITY_QUALIFICATION_SCHEMA_VERSION
    json_role: str = CV_QUALITY_QUALIFICATION_JSON_ROLE

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version
            not in (
                _CV_QUALITY_QUALIFICATION_LEGACY_SCHEMA_VERSION,
                CV_QUALITY_QUALIFICATION_SCHEMA_VERSION,
            )
        ):
            raise ValueError(
                "unsupported CV quality qualification schema version"
            )
        if self.json_role != CV_QUALITY_QUALIFICATION_JSON_ROLE:
            raise ValueError(
                "unexpected CV quality qualification json_role"
            )
        object.__setattr__(
            self,
            "capability_key",
            _text(self.capability_key, "capability_key"),
        )
        if not isinstance(self.assessment, CVQualityAssessment):
            raise TypeError(
                "assessment must be a CVQualityAssessment"
            )
        created = _utc_timestamp(
            self.created_at_utc,
            "created_at_utc",
        )
        valid_from = _utc_timestamp(
            self.valid_from_utc,
            "valid_from_utc",
        )
        valid_until = _utc_timestamp(
            self.valid_until_utc,
            "valid_until_utc",
            required=False,
        )
        created_dt = _parse_utc(created, "created_at_utc")
        valid_from_dt = _parse_utc(valid_from, "valid_from_utc")
        if valid_from_dt < created_dt:
            raise ValueError(
                "valid_from_utc must not precede record creation"
            )
        if (
            valid_until
            and _parse_utc(valid_until, "valid_until_utc")
            <= valid_from_dt
        ):
            raise ValueError(
                "valid_until_utc must follow valid_from_utc"
            )
        object.__setattr__(self, "created_at_utc", created)
        object.__setattr__(self, "valid_from_utc", valid_from)
        object.__setattr__(self, "valid_until_utc", valid_until)
        for name in (
            "code_identity_ref",
            "build_manifest_ref",
            "environment_profile_ref",
            "settings_snapshot_ref",
            "executor_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(
                    getattr(self, name),
                    name,
                    required=False,
                ),
            )
        object.__setattr__(
            self,
            "environment_qualification_ref",
            _optional_environment_qualification_ref(
                self.environment_qualification_ref,
                "environment_qualification_ref",
            ),
        )
        if (
            self.schema_version
            == _CV_QUALITY_QUALIFICATION_LEGACY_SCHEMA_VERSION
            and self.environment_qualification_ref
        ):
            raise ValueError(
                "legacy quality qualification schema cannot carry "
                "environment_qualification_ref"
            )
        object.__setattr__(
            self,
            "model_manifest_refs",
            _refs(self.model_manifest_refs, "model_manifest_refs"),
        )
        object.__setattr__(
            self,
            "reviewer_refs",
            _refs(self.reviewer_refs, "reviewer_refs"),
        )
        object.__setattr__(
            self,
            "supersedes_record_ref",
            _optional_record_ref(
                self.supersedes_record_ref,
                "supersedes_record_ref",
            ),
        )
        if self.assessment.evaluation_state is CVQualityEvaluationState.COMPLETE:
            missing = tuple(
                name
                for name in (
                    "code_identity_ref",
                    "build_manifest_ref",
                    "environment_profile_ref",
                    "settings_snapshot_ref",
                    "executor_ref",
                )
                if not getattr(self, name)
            )
            if missing or not self.reviewer_refs:
                raise ValueError(
                    "complete qualification requires exact provenance, "
                    "executor, and reviewer refs"
                )
        expected_ref = (
            "cvq:sha256:" + _content_digest(self._content_payload())
        )
        supplied_ref = _optional_record_ref(
            self.record_ref,
            "record_ref",
        )
        if supplied_ref and supplied_ref != expected_ref:
            raise ValueError(
                "CV quality qualification record digest mismatch"
            )
        object.__setattr__(self, "record_ref", expected_ref)
        if (
            len(_canonical_json_bytes(self.to_dict()))
            > CV_QUALITY_QUALIFICATION_MAX_BYTES
        ):
            raise ValueError(
                "CV quality qualification record exceeds its byte budget"
            )

    def _content_payload(self) -> dict[str, Any]:
        payload = {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "capability_key": self.capability_key,
            "assessment": self.assessment.to_dict(),
            "created_at_utc": self.created_at_utc,
            "valid_from_utc": self.valid_from_utc,
            "valid_until_utc": self.valid_until_utc,
            "code_identity_ref": self.code_identity_ref,
            "build_manifest_ref": self.build_manifest_ref,
            "environment_profile_ref": self.environment_profile_ref,
            "model_manifest_refs": list(self.model_manifest_refs),
            "settings_snapshot_ref": self.settings_snapshot_ref,
            "executor_ref": self.executor_ref,
            "reviewer_refs": list(self.reviewer_refs),
            "supersedes_record_ref": self.supersedes_record_ref,
        }
        if (
            self.schema_version
            >= CV_QUALITY_QUALIFICATION_SCHEMA_VERSION
        ):
            payload["environment_qualification_ref"] = (
                self.environment_qualification_ref
            )
        return payload

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_payload(),
            "record_ref": self.record_ref,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVQualityQualificationRecord":
        if not isinstance(value, Mapping):
            raise TypeError(
                "CVQualityQualificationRecord must be a mapping"
            )
        schema_version = value.get("schema_version")
        expected = {
            "json_role",
            "schema_version",
            "record_ref",
            "capability_key",
            "assessment",
            "created_at_utc",
            "valid_from_utc",
            "valid_until_utc",
            "code_identity_ref",
            "build_manifest_ref",
            "environment_profile_ref",
            "model_manifest_refs",
            "settings_snapshot_ref",
            "executor_ref",
            "reviewer_refs",
            "supersedes_record_ref",
        }
        if schema_version == CV_QUALITY_QUALIFICATION_SCHEMA_VERSION:
            expected.add("environment_qualification_ref")
        data = _strict_mapping(
            value,
            field_name="CVQualityQualificationRecord",
            expected=expected,
        )
        return cls(
            capability_key=data["capability_key"],
            assessment=CVQualityAssessment.from_mapping(
                data["assessment"]
            ),
            created_at_utc=data["created_at_utc"],
            valid_from_utc=data["valid_from_utc"],
            valid_until_utc=data["valid_until_utc"],
            code_identity_ref=data["code_identity_ref"],
            build_manifest_ref=data["build_manifest_ref"],
            environment_profile_ref=data["environment_profile_ref"],
            environment_qualification_ref=(
                data.get("environment_qualification_ref", "")
            ),
            model_manifest_refs=data["model_manifest_refs"],
            settings_snapshot_ref=data["settings_snapshot_ref"],
            executor_ref=data["executor_ref"],
            reviewer_refs=data["reviewer_refs"],
            supersedes_record_ref=data["supersedes_record_ref"],
            record_ref=data["record_ref"],
            schema_version=data["schema_version"],
            json_role=data["json_role"],
        )

    def validity_at(
        self,
        when_utc: str,
        *,
        superseded_by_ref: str = "",
    ) -> CVQualityValidityState:
        instant = _parse_utc(when_utc, "when_utc")
        superseded_by = _optional_record_ref(
            superseded_by_ref,
            "superseded_by_ref",
        )
        if superseded_by:
            if superseded_by == self.record_ref:
                raise ValueError(
                    "a quality record cannot supersede itself"
                )
            return CVQualityValidityState.SUPERSEDED
        if instant < _parse_utc(
            self.valid_from_utc,
            "valid_from_utc",
        ):
            return CVQualityValidityState.NOT_YET_VALID
        if self.valid_until_utc and instant >= _parse_utc(
            self.valid_until_utc,
            "valid_until_utc",
        ):
            return CVQualityValidityState.EXPIRED
        return CVQualityValidityState.CURRENT


@dataclass(frozen=True, slots=True)
class CVQualityRecordReadResult:
    status: CVQualityRecordReadStatus
    requested_ref: str
    record: CVQualityQualificationRecord | None = None
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVQualityRecordReadStatus)
            else CVQualityRecordReadStatus(str(self.status))
        )
        requested_ref = _optional_record_ref(
            self.requested_ref,
            "requested_ref",
        )
        if not requested_ref:
            raise ValueError("requested_ref is required")
        issues = _issue_codes(self.issue_codes)
        if status is CVQualityRecordReadStatus.AVAILABLE:
            if (
                not isinstance(
                    self.record,
                    CVQualityQualificationRecord,
                )
                or self.record.record_ref != requested_ref
                or issues
            ):
                raise ValueError(
                    "available quality read must contain the exact record"
                )
        elif self.record is not None or not issues:
            raise ValueError(
                "unavailable/failed quality read needs issues and no record"
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "requested_ref", requested_ref)
        object.__setattr__(self, "issue_codes", issues)


class CVQualityRecordReader(Protocol):
    """Injected owner reader; implementations must return explicit status."""

    def read_quality_record(
        self,
        record_ref: str,
    ) -> CVQualityRecordReadResult: ...


def canonical_quality_record_bytes(
    record: CVQualityQualificationRecord | Mapping[str, Any],
) -> bytes:
    if isinstance(record, CVQualityQualificationRecord):
        normalized = record
    elif isinstance(record, Mapping):
        normalized = CVQualityQualificationRecord.from_mapping(record)
    else:
        raise TypeError(
            "quality record must be typed or a strict mapping"
        )
    encoded = _canonical_json_bytes(normalized.to_dict())
    if len(encoded) > CV_QUALITY_QUALIFICATION_MAX_BYTES:
        raise ValueError(
            "CV quality qualification record exceeds its byte budget"
        )
    return encoded


def decode_quality_record_bytes(
    raw: bytes,
) -> CVQualityQualificationRecord:
    if not isinstance(raw, bytes):
        raise TypeError("quality record payload must be bytes")
    if not raw or len(raw) > CV_QUALITY_QUALIFICATION_MAX_BYTES:
        raise ValueError("quality record payload violates its byte budget")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "quality record payload must be valid UTF-8 JSON"
        ) from exc
    if not isinstance(payload, Mapping):
        raise TypeError("quality record JSON must contain an object")
    return CVQualityQualificationRecord.from_mapping(payload)


__all__ = [
    "CV_QUALITY_QUALIFICATION_JSON_ROLE",
    "CV_QUALITY_QUALIFICATION_MAX_BYTES",
    "CV_QUALITY_QUALIFICATION_SCHEMA_VERSION",
    "CVQualityAssessment",
    "CVQualityDecision",
    "CVQualityEvaluationState",
    "CVQualityEvidenceRef",
    "CVQualityMetricObservation",
    "CVQualityQualificationRecord",
    "CVQualityRecordReadResult",
    "CVQualityRecordReader",
    "CVQualityRecordReadStatus",
    "CVQualityValidityState",
    "canonical_quality_record_bytes",
    "decode_quality_record_bytes",
    "normalize_quality_record_ref",
]
