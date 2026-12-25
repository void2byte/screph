"""Bounded, observation-only Plan 42C execution baseline contracts.

The opt-in capture script owns execution.  This module owns only the typed
readback and identity comparison of its explicit report.  It does not derive
paths, persist history, assign budgets, or produce a readiness verdict.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from enum import Enum
from typing import Any, Mapping


CV_PERFORMANCE_EXECUTION_BASELINE_SCHEMA_VERSION = "1.0.0"
CV_PERFORMANCE_EXECUTION_BASELINE_JSON_ROLE = (
    "cv_performance_execution_baseline"
)
CV_PERFORMANCE_EXECUTION_BASELINE_CAPTURE_SCOPE = "dev-local"
CV_PERFORMANCE_EXECUTION_BASELINE_QUALIFICATION_STATE = "unqualified"
CV_PERFORMANCE_EXECUTION_BASELINE_MAX_BYTES = 64 * 1024
CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_SCHEMA_VERSION = "1.0.0"
CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_JSON_ROLE = (
    "cv_performance_sequence_query_baseline"
)
CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_MAX_BYTES = 64 * 1024

_SEQUENCE_QUERY_OPERATIONS = {
    "result_catalog_inventory",
    "presentation_viewport",
}


class CVPerformanceBaselineReadStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class CVPerformanceBaselineComparisonStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _text(value: object, field_name: str, *, max_length: int = 512) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract")
    return normalized


def _digest(value: object, field_name: str) -> str:
    normalized = _text(value, field_name).lower()
    if (
        not normalized.startswith("sha256:")
        or len(normalized) != len("sha256:") + 64
        or any(
            character not in "0123456789abcdef"
            for character in normalized.removeprefix("sha256:")
        )
    ):
        raise ValueError(
            f"{field_name} must use canonical sha256:<64 lowercase hex>"
        )
    return normalized


def _utc(value: object, field_name: str) -> str:
    normalized = _text(value, field_name)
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


def _positive_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _int_tuple(
    values: object,
    field_name: str,
    *,
    positive: bool = False,
) -> tuple[int, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, list):
        raise TypeError(f"{field_name} must be a JSON list")
    normalized = tuple(
        (
            _positive_int(item, f"{field_name} item")
            if positive
            else _non_negative_int(item, f"{field_name} item")
        )
        for item in values
    )
    if not normalized:
        raise ValueError(f"{field_name} must not be empty")
    if len(normalized) > 64:
        raise ValueError(f"{field_name} exceeds its bounded contract")
    return normalized


def _canonical_payload_bytes(payload: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            dict(payload),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class CVPerformanceExecutionBaselineSample:
    workload_id: str
    fixture_id: str
    workload_profile_digest: str
    representation: str
    warmup_iterations: int
    sample_count: int
    process_time_ns: tuple[int, ...]
    wall_time_ns: tuple[int, ...]
    trace_count: int
    result_shape: tuple[int, ...]
    result_dtype: str
    result_sha256: str

    def __post_init__(self) -> None:
        for name in ("workload_id", "fixture_id", "representation", "result_dtype"):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        if self.representation not in {"linear", "graph"}:
            raise ValueError("representation is outside the execution contract")
        object.__setattr__(
            self,
            "workload_profile_digest",
            _digest(self.workload_profile_digest, "workload_profile_digest"),
        )
        object.__setattr__(
            self,
            "result_sha256",
            _digest(self.result_sha256, "result_sha256"),
        )
        warmup = _non_negative_int(
            self.warmup_iterations,
            "warmup_iterations",
        )
        sample_count = _positive_int(self.sample_count, "sample_count")
        process = tuple(
            _non_negative_int(item, "process_time_ns item")
            for item in tuple(self.process_time_ns)
        )
        wall = tuple(
            _non_negative_int(item, "wall_time_ns item")
            for item in tuple(self.wall_time_ns)
        )
        if len(process) != sample_count or len(wall) != sample_count:
            raise ValueError(
                "timing sample lengths must equal sample_count"
            )
        shape = tuple(
            _positive_int(item, "result_shape item")
            for item in tuple(self.result_shape)
        )
        if not shape or len(shape) > 8:
            raise ValueError("result_shape is outside its bounded contract")
        object.__setattr__(self, "warmup_iterations", warmup)
        object.__setattr__(self, "sample_count", sample_count)
        object.__setattr__(self, "process_time_ns", process)
        object.__setattr__(self, "wall_time_ns", wall)
        object.__setattr__(self, "trace_count", _non_negative_int(
            self.trace_count,
            "trace_count",
        ))
        object.__setattr__(self, "result_shape", shape)

    @staticmethod
    def _percentile(values: tuple[int, ...], percentile: int) -> int:
        ordered = sorted(values)
        index = max(
            0,
            (percentile * len(ordered) + 99) // 100 - 1,
        )
        return ordered[index]

    @property
    def p50_process_time_ns(self) -> int:
        return self._percentile(self.process_time_ns, 50)

    @property
    def p95_process_time_ns(self) -> int:
        return self._percentile(self.process_time_ns, 95)

    @property
    def p50_wall_time_ns(self) -> int:
        return self._percentile(self.wall_time_ns, 50)

    @property
    def p95_wall_time_ns(self) -> int:
        return self._percentile(self.wall_time_ns, 95)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workload_id": self.workload_id,
            "fixture_id": self.fixture_id,
            "workload_profile_digest": self.workload_profile_digest,
            "representation": self.representation,
            "warmup_iterations": self.warmup_iterations,
            "sample_count": self.sample_count,
            "process_time_ns": list(self.process_time_ns),
            "wall_time_ns": list(self.wall_time_ns),
            "trace_count": self.trace_count,
            "result_shape": list(self.result_shape),
            "result_dtype": self.result_dtype,
            "result_sha256": self.result_sha256,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVPerformanceExecutionBaselineSample":
        if not isinstance(value, Mapping):
            raise TypeError("execution baseline sample must be a mapping")
        payload = dict(value)
        expected = {
            "workload_id",
            "fixture_id",
            "workload_profile_digest",
            "representation",
            "warmup_iterations",
            "sample_count",
            "process_time_ns",
            "wall_time_ns",
            "trace_count",
            "result_shape",
            "result_dtype",
            "result_sha256",
        }
        if set(payload) != expected:
            raise ValueError("execution baseline sample keys drifted")
        return cls(
            workload_id=payload["workload_id"],
            fixture_id=payload["fixture_id"],
            workload_profile_digest=payload["workload_profile_digest"],
            representation=payload["representation"],
            warmup_iterations=payload["warmup_iterations"],
            sample_count=payload["sample_count"],
            process_time_ns=tuple(
                _int_tuple(payload["process_time_ns"], "process_time_ns")
            ),
            wall_time_ns=tuple(
                _int_tuple(payload["wall_time_ns"], "wall_time_ns")
            ),
            trace_count=payload["trace_count"],
            result_shape=tuple(
                _int_tuple(
                    payload["result_shape"],
                    "result_shape",
                    positive=True,
                )
            ),
            result_dtype=payload["result_dtype"],
            result_sha256=payload["result_sha256"],
        )


@dataclass(frozen=True, slots=True)
class CVPerformanceExecutionBaselineReport:
    captured_at_utc: str
    host_profile_digest: str
    build_profile_manifest_digest: str
    workload_catalog_digest: str
    profiles: tuple[CVPerformanceExecutionBaselineSample, ...]
    json_role: str = CV_PERFORMANCE_EXECUTION_BASELINE_JSON_ROLE
    schema_version: str = CV_PERFORMANCE_EXECUTION_BASELINE_SCHEMA_VERSION
    capture_scope: str = CV_PERFORMANCE_EXECUTION_BASELINE_CAPTURE_SCOPE
    qualification_state: str = (
        CV_PERFORMANCE_EXECUTION_BASELINE_QUALIFICATION_STATE
    )

    def __post_init__(self) -> None:
        if self.json_role != CV_PERFORMANCE_EXECUTION_BASELINE_JSON_ROLE:
            raise ValueError("execution baseline json_role drifted")
        if self.schema_version != CV_PERFORMANCE_EXECUTION_BASELINE_SCHEMA_VERSION:
            raise ValueError("execution baseline schema_version drifted")
        if self.capture_scope != CV_PERFORMANCE_EXECUTION_BASELINE_CAPTURE_SCOPE:
            raise ValueError("execution baseline capture_scope drifted")
        if (
            self.qualification_state
            != CV_PERFORMANCE_EXECUTION_BASELINE_QUALIFICATION_STATE
        ):
            raise ValueError("execution baseline must remain unqualified")
        object.__setattr__(
            self,
            "captured_at_utc",
            _utc(self.captured_at_utc, "captured_at_utc"),
        )
        for name in (
            "host_profile_digest",
            "build_profile_manifest_digest",
            "workload_catalog_digest",
        ):
            object.__setattr__(
                self,
                name,
                _digest(getattr(self, name), name),
            )
        profiles = tuple(self.profiles)
        if not profiles or len(profiles) > 64:
            raise ValueError("execution baseline profiles are outside bounds")
        if any(
            not isinstance(item, CVPerformanceExecutionBaselineSample)
            for item in profiles
        ):
            raise TypeError("execution baseline profiles must be typed samples")
        workload_ids = tuple(item.workload_id for item in profiles)
        if len(set(workload_ids)) != len(workload_ids):
            raise ValueError("execution baseline workload ids must be unique")
        object.__setattr__(self, "profiles", profiles)
        if len(self.canonical_bytes()) > CV_PERFORMANCE_EXECUTION_BASELINE_MAX_BYTES:
            raise ValueError("execution baseline exceeds its byte budget")

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "capture_scope": self.capture_scope,
            "qualification_state": self.qualification_state,
            "captured_at_utc": self.captured_at_utc,
            "host_profile_digest": self.host_profile_digest,
            "build_profile_manifest_digest": self.build_profile_manifest_digest,
            "workload_catalog_digest": self.workload_catalog_digest,
            "profiles": [item.to_dict() for item in self.profiles],
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_payload_bytes(self.to_dict())

    @property
    def report_ref(self) -> str:
        return "cvpbr:sha256:" + hashlib.sha256(
            self.canonical_bytes()
        ).hexdigest()

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVPerformanceExecutionBaselineReport":
        if not isinstance(value, Mapping):
            raise TypeError("execution baseline report must be a mapping")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "capture_scope",
            "qualification_state",
            "captured_at_utc",
            "host_profile_digest",
            "build_profile_manifest_digest",
            "workload_catalog_digest",
            "profiles",
        }
        if set(payload) != expected:
            raise ValueError("execution baseline report keys drifted")
        raw_profiles = payload["profiles"]
        if not isinstance(raw_profiles, list):
            raise TypeError("execution baseline profiles must be a list")
        return cls(
            captured_at_utc=payload["captured_at_utc"],
            host_profile_digest=payload["host_profile_digest"],
            build_profile_manifest_digest=payload[
                "build_profile_manifest_digest"
            ],
            workload_catalog_digest=payload["workload_catalog_digest"],
            profiles=tuple(
                CVPerformanceExecutionBaselineSample.from_mapping(item)
                for item in raw_profiles
            ),
            json_role=payload["json_role"],
            schema_version=payload["schema_version"],
            capture_scope=payload["capture_scope"],
            qualification_state=payload["qualification_state"],
        )


@dataclass(frozen=True, slots=True)
class CVPerformanceBaselineReadResult:
    status: CVPerformanceBaselineReadStatus
    requested_ref: str
    report: CVPerformanceExecutionBaselineReport | None = None
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVPerformanceBaselineReadStatus)
            else CVPerformanceBaselineReadStatus(str(self.status))
        )
        requested = normalize_performance_baseline_ref(self.requested_ref)
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if status is CVPerformanceBaselineReadStatus.AVAILABLE:
            if (
                not isinstance(
                    self.report,
                    CVPerformanceExecutionBaselineReport,
                )
                or issues
            ):
                raise ValueError("available read needs one report and no issues")
        elif self.report is not None or not issues:
            raise ValueError("unavailable/failed read needs issue codes")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "requested_ref", requested)
        object.__setattr__(self, "issue_codes", issues)


def normalize_performance_baseline_ref(value: object) -> str:
    normalized = _text(value, "report_ref").lower()
    if (
        not normalized.startswith("cvpbr:sha256:")
        or len(normalized) != len("cvpbr:sha256:") + 64
        or any(
            character not in "0123456789abcdef"
            for character in normalized.removeprefix("cvpbr:sha256:")
        )
    ):
        raise ValueError("report_ref must use cvpbr:sha256:<64 lowercase hex")
    return normalized


def decode_performance_execution_baseline_bytes(
    raw: bytes,
) -> CVPerformanceExecutionBaselineReport:
    encoded = bytes(raw or b"")
    if (
        not encoded
        or len(encoded) > CV_PERFORMANCE_EXECUTION_BASELINE_MAX_BYTES
    ):
        raise ValueError("execution baseline bytes exceed their bound")
    try:
        payload = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("execution baseline is not UTF-8 JSON") from exc
    report = CVPerformanceExecutionBaselineReport.from_mapping(payload)
    if report.canonical_bytes() != encoded:
        raise ValueError("execution baseline is not canonical")
    return report


def read_performance_execution_baseline_path(
    path: str | Path,
    *,
    expected_ref: str,
) -> CVPerformanceBaselineReadResult:
    requested = normalize_performance_baseline_ref(expected_ref)
    target = Path(path)
    try:
        if not target.exists():
            return CVPerformanceBaselineReadResult(
                CVPerformanceBaselineReadStatus.UNAVAILABLE,
                requested,
                issue_codes=("performance.baseline_unavailable",),
            )
        if not target.is_file():
            raise ValueError("execution baseline path is not a file")
        report = decode_performance_execution_baseline_bytes(
            target.read_bytes()
        )
        if report.report_ref != requested:
            return CVPerformanceBaselineReadResult(
                CVPerformanceBaselineReadStatus.FAILED,
                requested,
                issue_codes=("performance.baseline_ref_mismatch",),
            )
        return CVPerformanceBaselineReadResult(
            CVPerformanceBaselineReadStatus.AVAILABLE,
            requested,
            report=report,
        )
    except OSError:
        issues = ("performance.baseline_read_failed",)
    except (TypeError, ValueError):
        issues = ("performance.baseline_integrity_failed",)
    return CVPerformanceBaselineReadResult(
        CVPerformanceBaselineReadStatus.FAILED,
        requested,
        issue_codes=issues,
    )


@dataclass(frozen=True, slots=True)
class CVPerformanceBaselineDelta:
    workload_id: str
    baseline_p50_process_time_ns: int
    candidate_p50_process_time_ns: int
    baseline_p50_wall_time_ns: int
    candidate_p50_wall_time_ns: int
    process_delta_ns: int
    wall_delta_ns: int
    result_hash_changed: bool


@dataclass(frozen=True, slots=True)
class CVPerformanceBaselineComparison:
    status: str
    baseline_ref: str
    candidate_ref: str
    deltas: tuple[CVPerformanceBaselineDelta, ...] = ()
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(
                self.status,
                CVPerformanceBaselineComparisonStatus,
            )
            else CVPerformanceBaselineComparisonStatus(str(self.status))
        )
        if status not in {
            CVPerformanceBaselineComparisonStatus.AVAILABLE,
            CVPerformanceBaselineComparisonStatus.UNAVAILABLE,
            CVPerformanceBaselineComparisonStatus.FAILED,
        }:
            raise ValueError("unknown performance baseline comparison status")
        normalize_performance_baseline_ref(self.baseline_ref)
        normalize_performance_baseline_ref(self.candidate_ref)
        issues = tuple(dict.fromkeys(str(item).strip() for item in self.issue_codes))
        if status is CVPerformanceBaselineComparisonStatus.AVAILABLE:
            if issues or not self.deltas:
                raise ValueError("available comparison needs deltas and no issues")
        elif not issues or self.deltas:
            raise ValueError("unavailable/failed comparison needs issue codes only")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "issue_codes", issues)
        object.__setattr__(self, "deltas", tuple(self.deltas))


def compare_performance_execution_baselines(
    baseline: CVPerformanceExecutionBaselineReport,
    candidate: CVPerformanceExecutionBaselineReport,
) -> CVPerformanceBaselineComparison:
    if not isinstance(baseline, CVPerformanceExecutionBaselineReport):
        raise TypeError("baseline must be a typed execution baseline")
    if not isinstance(candidate, CVPerformanceExecutionBaselineReport):
        raise TypeError("candidate must be a typed execution baseline")
    issues = []
    for name in (
        "host_profile_digest",
        "build_profile_manifest_digest",
        "workload_catalog_digest",
        "capture_scope",
        "qualification_state",
    ):
        if getattr(baseline, name) != getattr(candidate, name):
            issues.append(f"performance.baseline_{name}_mismatch")
    baseline_by_id = {item.workload_id: item for item in baseline.profiles}
    candidate_by_id = {item.workload_id: item for item in candidate.profiles}
    if set(baseline_by_id) != set(candidate_by_id):
        issues.append("performance.baseline_workload_set_mismatch")
    if issues:
        return CVPerformanceBaselineComparison(
            CVPerformanceBaselineComparisonStatus.UNAVAILABLE,
            baseline.report_ref,
            candidate.report_ref,
            issue_codes=tuple(issues),
        )
    deltas = []
    for workload_id in sorted(baseline_by_id):
        left = baseline_by_id[workload_id]
        right = candidate_by_id[workload_id]
        if (
            left.fixture_id != right.fixture_id
            or left.workload_profile_digest != right.workload_profile_digest
            or left.representation != right.representation
            or left.warmup_iterations != right.warmup_iterations
            or left.sample_count != right.sample_count
            or left.result_shape != right.result_shape
            or left.result_dtype != right.result_dtype
        ):
            issues.append(
                "performance.baseline_result_contract_mismatch"
            )
            continue
        deltas.append(
            CVPerformanceBaselineDelta(
                workload_id=workload_id,
                baseline_p50_process_time_ns=left.p50_process_time_ns,
                candidate_p50_process_time_ns=right.p50_process_time_ns,
                baseline_p50_wall_time_ns=left.p50_wall_time_ns,
                candidate_p50_wall_time_ns=right.p50_wall_time_ns,
                process_delta_ns=(
                    right.p50_process_time_ns - left.p50_process_time_ns
                ),
                wall_delta_ns=(
                    right.p50_wall_time_ns - left.p50_wall_time_ns
                ),
                result_hash_changed=(
                    left.result_sha256 != right.result_sha256
                ),
            )
        )
    if issues:
        return CVPerformanceBaselineComparison(
            CVPerformanceBaselineComparisonStatus.UNAVAILABLE,
            baseline.report_ref,
            candidate.report_ref,
            issue_codes=tuple(dict.fromkeys(issues)),
        )
    return CVPerformanceBaselineComparison(
        CVPerformanceBaselineComparisonStatus.AVAILABLE,
        baseline.report_ref,
        candidate.report_ref,
        deltas=tuple(deltas),
    )


@dataclass(frozen=True, slots=True)
class CVPerformanceSequenceQueryBaselineSample:
    """One bounded, indexed Sequence query observation."""

    workload_id: str
    fixture_id: str
    workload_profile_digest: str
    operation: str
    warmup_iterations: int
    sample_count: int
    process_time_ns: tuple[int, ...]
    wall_time_ns: tuple[int, ...]
    request_limit: int
    scope_frame_count: int
    output_channel_count: int
    entity_count: int
    issue_count: int
    timeline_point_count: int
    active_sample_count: int
    output_row_count: int
    plot_point_count: int
    result_sha256: str
    indexed_required: bool = True

    def __post_init__(self) -> None:
        for name in ("workload_id", "fixture_id", "operation"):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        if self.operation not in _SEQUENCE_QUERY_OPERATIONS:
            raise ValueError("operation is outside the Sequence query contract")
        object.__setattr__(
            self,
            "workload_profile_digest",
            _digest(self.workload_profile_digest, "workload_profile_digest"),
        )
        object.__setattr__(
            self,
            "result_sha256",
            _digest(self.result_sha256, "result_sha256"),
        )
        if self.indexed_required is not True:
            raise ValueError("Sequence observations require the existing index")
        warmup = _non_negative_int(
            self.warmup_iterations,
            "warmup_iterations",
        )
        sample_count = _positive_int(self.sample_count, "sample_count")
        process = tuple(
            _non_negative_int(item, "process_time_ns item")
            for item in tuple(self.process_time_ns)
        )
        wall = tuple(
            _non_negative_int(item, "wall_time_ns item")
            for item in tuple(self.wall_time_ns)
        )
        if len(process) != sample_count or len(wall) != sample_count:
            raise ValueError("timing sample lengths must equal sample_count")
        counts = {
            name: _non_negative_int(getattr(self, name), name)
            for name in (
                "output_channel_count",
                "entity_count",
                "issue_count",
                "timeline_point_count",
                "active_sample_count",
                "output_row_count",
                "plot_point_count",
            )
        }
        if self.operation == "result_catalog_inventory":
            if counts["output_channel_count"] < 1 or any(
                counts[name]
                for name in (
                    "timeline_point_count",
                    "active_sample_count",
                    "output_row_count",
                    "plot_point_count",
                )
            ):
                raise ValueError("inventory result counts drifted")
        elif (
            any(
                counts[name]
                for name in (
                    "output_channel_count",
                    "entity_count",
                    "issue_count",
                )
            )
            or counts["timeline_point_count"] < 1
            or counts["active_sample_count"] < 1
            or counts["output_row_count"] < 1
            or counts["plot_point_count"] < 1
        ):
            raise ValueError("presentation result counts drifted")
        object.__setattr__(self, "warmup_iterations", warmup)
        object.__setattr__(self, "sample_count", sample_count)
        object.__setattr__(self, "process_time_ns", process)
        object.__setattr__(self, "wall_time_ns", wall)
        object.__setattr__(
            self,
            "request_limit",
            _positive_int(self.request_limit, "request_limit"),
        )
        object.__setattr__(
            self,
            "scope_frame_count",
            _positive_int(self.scope_frame_count, "scope_frame_count"),
        )
        for name, value in counts.items():
            object.__setattr__(self, name, value)

    @property
    def p50_process_time_ns(self) -> int:
        return CVPerformanceExecutionBaselineSample._percentile(
            self.process_time_ns,
            50,
        )

    @property
    def p50_wall_time_ns(self) -> int:
        return CVPerformanceExecutionBaselineSample._percentile(
            self.wall_time_ns,
            50,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "workload_id": self.workload_id,
            "fixture_id": self.fixture_id,
            "workload_profile_digest": self.workload_profile_digest,
            "operation": self.operation,
            "warmup_iterations": self.warmup_iterations,
            "sample_count": self.sample_count,
            "process_time_ns": list(self.process_time_ns),
            "wall_time_ns": list(self.wall_time_ns),
            "indexed_required": self.indexed_required,
            "request_limit": self.request_limit,
            "scope_frame_count": self.scope_frame_count,
            "output_channel_count": self.output_channel_count,
            "entity_count": self.entity_count,
            "issue_count": self.issue_count,
            "timeline_point_count": self.timeline_point_count,
            "active_sample_count": self.active_sample_count,
            "output_row_count": self.output_row_count,
            "plot_point_count": self.plot_point_count,
            "result_sha256": self.result_sha256,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVPerformanceSequenceQueryBaselineSample":
        if not isinstance(value, Mapping):
            raise TypeError("Sequence query baseline sample must be a mapping")
        payload = dict(value)
        expected = {
            "workload_id",
            "fixture_id",
            "workload_profile_digest",
            "operation",
            "warmup_iterations",
            "sample_count",
            "process_time_ns",
            "wall_time_ns",
            "indexed_required",
            "request_limit",
            "scope_frame_count",
            "output_channel_count",
            "entity_count",
            "issue_count",
            "timeline_point_count",
            "active_sample_count",
            "output_row_count",
            "plot_point_count",
            "result_sha256",
        }
        if set(payload) != expected:
            raise ValueError("Sequence query baseline sample keys drifted")
        return cls(
            **{
                **payload,
                "process_time_ns": tuple(
                    _int_tuple(payload["process_time_ns"], "process_time_ns")
                ),
                "wall_time_ns": tuple(
                    _int_tuple(payload["wall_time_ns"], "wall_time_ns")
                ),
            }
        )


@dataclass(frozen=True, slots=True)
class CVPerformanceSequenceQueryBaselineReport:
    """Unqualified observation artifact for existing bounded Sequence reads."""

    captured_at_utc: str
    host_profile_digest: str
    build_profile_manifest_digest: str
    workload_catalog_digest: str
    profiles: tuple[CVPerformanceSequenceQueryBaselineSample, ...]
    json_role: str = CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_JSON_ROLE
    schema_version: str = (
        CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_SCHEMA_VERSION
    )
    capture_scope: str = CV_PERFORMANCE_EXECUTION_BASELINE_CAPTURE_SCOPE
    qualification_state: str = (
        CV_PERFORMANCE_EXECUTION_BASELINE_QUALIFICATION_STATE
    )

    def __post_init__(self) -> None:
        if self.json_role != CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_JSON_ROLE:
            raise ValueError("Sequence query baseline json_role drifted")
        if (
            self.schema_version
            != CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_SCHEMA_VERSION
        ):
            raise ValueError("Sequence query baseline schema_version drifted")
        if self.capture_scope != CV_PERFORMANCE_EXECUTION_BASELINE_CAPTURE_SCOPE:
            raise ValueError("Sequence query baseline capture_scope drifted")
        if (
            self.qualification_state
            != CV_PERFORMANCE_EXECUTION_BASELINE_QUALIFICATION_STATE
        ):
            raise ValueError("Sequence query baseline must remain unqualified")
        object.__setattr__(
            self,
            "captured_at_utc",
            _utc(self.captured_at_utc, "captured_at_utc"),
        )
        for name in (
            "host_profile_digest",
            "build_profile_manifest_digest",
            "workload_catalog_digest",
        ):
            object.__setattr__(
                self,
                name,
                _digest(getattr(self, name), name),
            )
        profiles = tuple(self.profiles)
        if not profiles or len(profiles) > 16:
            raise ValueError("Sequence query baseline profiles are outside bounds")
        if any(
            not isinstance(item, CVPerformanceSequenceQueryBaselineSample)
            for item in profiles
        ):
            raise TypeError("Sequence query baseline profiles must be typed")
        workload_ids = tuple(item.workload_id for item in profiles)
        if len(set(workload_ids)) != len(workload_ids):
            raise ValueError("Sequence query workload ids must be unique")
        object.__setattr__(self, "profiles", profiles)
        if (
            len(self.canonical_bytes())
            > CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_MAX_BYTES
        ):
            raise ValueError("Sequence query baseline exceeds its byte budget")

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "capture_scope": self.capture_scope,
            "qualification_state": self.qualification_state,
            "captured_at_utc": self.captured_at_utc,
            "host_profile_digest": self.host_profile_digest,
            "build_profile_manifest_digest": self.build_profile_manifest_digest,
            "workload_catalog_digest": self.workload_catalog_digest,
            "profiles": [item.to_dict() for item in self.profiles],
        }

    def canonical_bytes(self) -> bytes:
        return _canonical_payload_bytes(self.to_dict())

    @property
    def report_ref(self) -> str:
        return "cvpsqr:sha256:" + hashlib.sha256(
            self.canonical_bytes()
        ).hexdigest()

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVPerformanceSequenceQueryBaselineReport":
        if not isinstance(value, Mapping):
            raise TypeError("Sequence query baseline report must be a mapping")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "capture_scope",
            "qualification_state",
            "captured_at_utc",
            "host_profile_digest",
            "build_profile_manifest_digest",
            "workload_catalog_digest",
            "profiles",
        }
        if set(payload) != expected:
            raise ValueError("Sequence query baseline report keys drifted")
        raw_profiles = payload["profiles"]
        if not isinstance(raw_profiles, list):
            raise TypeError("Sequence query baseline profiles must be a list")
        return cls(
            captured_at_utc=payload["captured_at_utc"],
            host_profile_digest=payload["host_profile_digest"],
            build_profile_manifest_digest=payload[
                "build_profile_manifest_digest"
            ],
            workload_catalog_digest=payload["workload_catalog_digest"],
            profiles=tuple(
                CVPerformanceSequenceQueryBaselineSample.from_mapping(item)
                for item in raw_profiles
            ),
            json_role=payload["json_role"],
            schema_version=payload["schema_version"],
            capture_scope=payload["capture_scope"],
            qualification_state=payload["qualification_state"],
        )


@dataclass(frozen=True, slots=True)
class CVPerformanceSequenceQueryBaselineReadResult:
    status: CVPerformanceBaselineReadStatus
    requested_ref: str
    report: CVPerformanceSequenceQueryBaselineReport | None = None
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(self.status, CVPerformanceBaselineReadStatus)
            else CVPerformanceBaselineReadStatus(str(self.status))
        )
        requested = normalize_performance_sequence_query_baseline_ref(
            self.requested_ref
        )
        issues = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in self.issue_codes
                if str(item).strip()
            )
        )
        if status is CVPerformanceBaselineReadStatus.AVAILABLE:
            if (
                not isinstance(
                    self.report,
                    CVPerformanceSequenceQueryBaselineReport,
                )
                or issues
            ):
                raise ValueError("available read needs one report and no issues")
        elif self.report is not None or not issues:
            raise ValueError("unavailable/failed read needs issue codes")
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "requested_ref", requested)
        object.__setattr__(self, "issue_codes", issues)


def normalize_performance_sequence_query_baseline_ref(
    value: object,
) -> str:
    normalized = _text(value, "report_ref").lower()
    prefix = "cvpsqr:sha256:"
    if (
        not normalized.startswith(prefix)
        or len(normalized) != len(prefix) + 64
        or any(
            character not in "0123456789abcdef"
            for character in normalized.removeprefix(prefix)
        )
    ):
        raise ValueError(
            "report_ref must use cvpsqr:sha256:<64 lowercase hex>"
        )
    return normalized


def decode_performance_sequence_query_baseline_bytes(
    raw: bytes,
) -> CVPerformanceSequenceQueryBaselineReport:
    encoded = bytes(raw or b"")
    if (
        not encoded
        or len(encoded) > CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_MAX_BYTES
    ):
        raise ValueError("Sequence query baseline bytes exceed their bound")
    try:
        payload = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Sequence query baseline is not UTF-8 JSON") from exc
    report = CVPerformanceSequenceQueryBaselineReport.from_mapping(payload)
    if report.canonical_bytes() != encoded:
        raise ValueError("Sequence query baseline is not canonical")
    return report


def read_performance_sequence_query_baseline_path(
    path: str | Path,
    *,
    expected_ref: str,
) -> CVPerformanceSequenceQueryBaselineReadResult:
    requested = normalize_performance_sequence_query_baseline_ref(
        expected_ref
    )
    target = Path(path)
    try:
        if not target.exists():
            return CVPerformanceSequenceQueryBaselineReadResult(
                CVPerformanceBaselineReadStatus.UNAVAILABLE,
                requested,
                issue_codes=("performance.sequence_query_baseline_unavailable",),
            )
        if not target.is_file():
            raise ValueError("Sequence query baseline path is not a file")
        report = decode_performance_sequence_query_baseline_bytes(
            target.read_bytes()
        )
        if report.report_ref != requested:
            return CVPerformanceSequenceQueryBaselineReadResult(
                CVPerformanceBaselineReadStatus.FAILED,
                requested,
                issue_codes=("performance.sequence_query_baseline_ref_mismatch",),
            )
        return CVPerformanceSequenceQueryBaselineReadResult(
            CVPerformanceBaselineReadStatus.AVAILABLE,
            requested,
            report=report,
        )
    except OSError:
        issues = ("performance.sequence_query_baseline_read_failed",)
    except (TypeError, ValueError):
        issues = ("performance.sequence_query_baseline_integrity_failed",)
    return CVPerformanceSequenceQueryBaselineReadResult(
        CVPerformanceBaselineReadStatus.FAILED,
        requested,
        issue_codes=issues,
    )


__all__ = [
    "CV_PERFORMANCE_EXECUTION_BASELINE_CAPTURE_SCOPE",
    "CV_PERFORMANCE_EXECUTION_BASELINE_JSON_ROLE",
    "CV_PERFORMANCE_EXECUTION_BASELINE_MAX_BYTES",
    "CV_PERFORMANCE_EXECUTION_BASELINE_QUALIFICATION_STATE",
    "CV_PERFORMANCE_EXECUTION_BASELINE_SCHEMA_VERSION",
    "CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_JSON_ROLE",
    "CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_MAX_BYTES",
    "CV_PERFORMANCE_SEQUENCE_QUERY_BASELINE_SCHEMA_VERSION",
    "CVPerformanceBaselineComparison",
    "CVPerformanceBaselineComparisonStatus",
    "CVPerformanceBaselineDelta",
    "CVPerformanceBaselineReadResult",
    "CVPerformanceBaselineReadStatus",
    "CVPerformanceExecutionBaselineReport",
    "CVPerformanceExecutionBaselineSample",
    "CVPerformanceSequenceQueryBaselineReadResult",
    "CVPerformanceSequenceQueryBaselineReport",
    "CVPerformanceSequenceQueryBaselineSample",
    "compare_performance_execution_baselines",
    "decode_performance_execution_baseline_bytes",
    "decode_performance_sequence_query_baseline_bytes",
    "normalize_performance_baseline_ref",
    "normalize_performance_sequence_query_baseline_ref",
    "read_performance_execution_baseline_path",
    "read_performance_sequence_query_baseline_path",
]
