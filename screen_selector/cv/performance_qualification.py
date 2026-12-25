"""Owner qualification for immutable Plan 42 environment observations.

The observation remains ``unqualified`` in ``performance_profiles``.  This
module records a separate, content-addressed owner decision and validates its
exact binding without introducing a directory, store, index, or release gate.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping

from .performance_profiles import (
    CVPerformanceEnvironmentRecord,
    performance_profile_digest,
)


CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_SCHEMA_VERSION = 1
CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_JSON_ROLE = (
    "cv_performance_environment_qualification_record"
)
CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_MAX_BYTES = 64 * 1024
CV_PERFORMANCE_ENVIRONMENT_QUALIFIED = "qualified"

_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_RECORD_REF_RE = re.compile(r"cvpeq:sha256:[0-9a-f]{64}\Z")


class CVPerformanceEnvironmentQualificationScope(str, Enum):
    DEV_REFERENCE_ACCURACY_ONLY = "dev_reference_accuracy_only"


class CVPerformanceEnvironmentQualificationValidity(str, Enum):
    NOT_YET_VALID = "not_yet_valid"
    CURRENT = "current"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class CVPerformanceEnvironmentQualificationReadStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


def _text(
    value: object,
    field_name: str,
    *,
    required: bool = True,
    max_length: int = 512,
) -> str:
    normalized = str(value or "").strip()
    if required and not normalized:
        raise ValueError(f"{field_name} is required")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract")
    return normalized


def _digest(value: object, field_name: str) -> str:
    normalized = _text(value, field_name).lower()
    if not _DIGEST_RE.fullmatch(normalized):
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


def _parse_utc(value: object, field_name: str) -> datetime:
    return datetime.fromisoformat(
        _utc(value, field_name).replace("Z", "+00:00")
    )


def _refs(
    values: object,
    field_name: str,
    *,
    max_items: int = 32,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(
        values,
        (list, tuple),
    ):
        raise TypeError(f"{field_name} must be a list or tuple")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item") for item in values
        )
    )
    if not normalized:
        raise ValueError(f"{field_name} must not be empty")
    if len(normalized) > max_items:
        raise ValueError(f"{field_name} exceeds its bounded contract")
    return normalized


def _optional_record_ref(value: object, field_name: str) -> str:
    normalized = _text(value, field_name, required=False).lower()
    if normalized and not _RECORD_REF_RE.fullmatch(normalized):
        raise ValueError(
            f"{field_name} must use cvpeq:sha256:<64 lowercase hex>"
        )
    return normalized


def normalize_performance_environment_qualification_ref(
    value: object,
) -> str:
    normalized = _optional_record_ref(value, "record_ref")
    if not normalized:
        raise ValueError("record_ref is required")
    return normalized


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_performance_environment_record_bytes(
    record: CVPerformanceEnvironmentRecord,
) -> bytes:
    if not isinstance(record, CVPerformanceEnvironmentRecord):
        raise TypeError("record must be a CVPerformanceEnvironmentRecord")
    return _canonical_bytes(record.to_dict())


def performance_environment_record_digest(
    record: CVPerformanceEnvironmentRecord,
) -> str:
    return (
        "sha256:"
        + hashlib.sha256(
            canonical_performance_environment_record_bytes(record)
        ).hexdigest()
    )


@dataclass(frozen=True, slots=True)
class CVPerformanceEnvironmentQualificationRecord:
    environment_record_id: str
    environment_record_digest: str
    environment_profile_ref: str
    capability_key: str
    host_profile_digest: str
    workload_profile_digest: str
    build_profile_manifest_digest: str
    qualification_scope: CVPerformanceEnvironmentQualificationScope
    qualification_policy_ref: str
    runtime_identity_refs: tuple[str, ...]
    issued_at_utc: str
    valid_from_utc: str
    valid_until_utc: str
    owner_ref: str
    reviewer_refs: tuple[str, ...]
    supersedes_record_ref: str = ""
    status: str = CV_PERFORMANCE_ENVIRONMENT_QUALIFIED
    record_ref: str = ""
    schema_version: int = (
        CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_SCHEMA_VERSION
    )
    json_role: str = CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_JSON_ROLE

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version
            != CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_SCHEMA_VERSION
            or self.json_role
            != CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_JSON_ROLE
        ):
            raise ValueError(
                "unsupported performance environment qualification schema"
            )
        for name in (
            "environment_record_id",
            "environment_profile_ref",
            "capability_key",
            "qualification_policy_ref",
            "owner_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        for name in (
            "environment_record_digest",
            "host_profile_digest",
            "workload_profile_digest",
            "build_profile_manifest_digest",
        ):
            object.__setattr__(
                self,
                name,
                _digest(getattr(self, name), name),
            )
        scope = (
            self.qualification_scope
            if isinstance(
                self.qualification_scope,
                CVPerformanceEnvironmentQualificationScope,
            )
            else CVPerformanceEnvironmentQualificationScope(
                str(self.qualification_scope)
            )
        )
        object.__setattr__(self, "qualification_scope", scope)
        if self.status != CV_PERFORMANCE_ENVIRONMENT_QUALIFIED:
            raise ValueError(
                "environment qualification record must be qualified"
            )
        runtime_refs = _refs(
            self.runtime_identity_refs,
            "runtime_identity_refs",
        )
        reviewers = _refs(self.reviewer_refs, "reviewer_refs", max_items=16)
        object.__setattr__(self, "runtime_identity_refs", runtime_refs)
        object.__setattr__(self, "reviewer_refs", reviewers)
        issued = _utc(self.issued_at_utc, "issued_at_utc")
        valid_from = _utc(self.valid_from_utc, "valid_from_utc")
        valid_until = _utc(self.valid_until_utc, "valid_until_utc")
        if _parse_utc(valid_from, "valid_from_utc") < _parse_utc(
            issued,
            "issued_at_utc",
        ):
            raise ValueError("valid_from_utc must not precede issuance")
        if _parse_utc(valid_until, "valid_until_utc") <= _parse_utc(
            valid_from,
            "valid_from_utc",
        ):
            raise ValueError("valid_until_utc must follow valid_from_utc")
        object.__setattr__(self, "issued_at_utc", issued)
        object.__setattr__(self, "valid_from_utc", valid_from)
        object.__setattr__(self, "valid_until_utc", valid_until)
        object.__setattr__(
            self,
            "supersedes_record_ref",
            _optional_record_ref(
                self.supersedes_record_ref,
                "supersedes_record_ref",
            ),
        )
        expected_ref = (
            "cvpeq:sha256:"
            + hashlib.sha256(_canonical_bytes(self._content_payload())).hexdigest()
        )
        supplied_ref = str(self.record_ref or "").strip().lower()
        if supplied_ref and supplied_ref != expected_ref:
            raise ValueError(
                "performance environment qualification digest mismatch"
            )
        object.__setattr__(self, "record_ref", expected_ref)

    def _content_payload(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "environment_record_id": self.environment_record_id,
            "environment_record_digest": self.environment_record_digest,
            "environment_profile_ref": self.environment_profile_ref,
            "capability_key": self.capability_key,
            "host_profile_digest": self.host_profile_digest,
            "workload_profile_digest": self.workload_profile_digest,
            "build_profile_manifest_digest": (
                self.build_profile_manifest_digest
            ),
            "qualification_scope": self.qualification_scope.value,
            "qualification_policy_ref": self.qualification_policy_ref,
            "runtime_identity_refs": list(self.runtime_identity_refs),
            "issued_at_utc": self.issued_at_utc,
            "valid_from_utc": self.valid_from_utc,
            "valid_until_utc": self.valid_until_utc,
            "owner_ref": self.owner_ref,
            "reviewer_refs": list(self.reviewer_refs),
            "supersedes_record_ref": self.supersedes_record_ref,
            "status": self.status,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self._content_payload(), "record_ref": self.record_ref}

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "CVPerformanceEnvironmentQualificationRecord":
        if not isinstance(value, Mapping):
            raise TypeError("environment qualification must be a mapping")
        payload = dict(value)
        expected = {
            "json_role",
            "schema_version",
            "environment_record_id",
            "environment_record_digest",
            "environment_profile_ref",
            "capability_key",
            "host_profile_digest",
            "workload_profile_digest",
            "build_profile_manifest_digest",
            "qualification_scope",
            "qualification_policy_ref",
            "runtime_identity_refs",
            "issued_at_utc",
            "valid_from_utc",
            "valid_until_utc",
            "owner_ref",
            "reviewer_refs",
            "supersedes_record_ref",
            "status",
            "record_ref",
        }
        if set(payload) != expected:
            raise ValueError(
                "environment qualification fields do not match its schema"
            )
        return cls(**payload)

    def validity_at(
        self,
        at_utc: str,
        *,
        superseded_by_ref: str = "",
    ) -> CVPerformanceEnvironmentQualificationValidity:
        if superseded_by_ref:
            normalize_performance_environment_qualification_ref(
                superseded_by_ref
            )
            return CVPerformanceEnvironmentQualificationValidity.SUPERSEDED
        instant = _parse_utc(at_utc, "at_utc")
        if instant < _parse_utc(self.valid_from_utc, "valid_from_utc"):
            return CVPerformanceEnvironmentQualificationValidity.NOT_YET_VALID
        if instant >= _parse_utc(self.valid_until_utc, "valid_until_utc"):
            return CVPerformanceEnvironmentQualificationValidity.EXPIRED
        return CVPerformanceEnvironmentQualificationValidity.CURRENT


def validate_environment_qualification_binding(
    qualification: CVPerformanceEnvironmentQualificationRecord,
    environment: CVPerformanceEnvironmentRecord,
) -> None:
    if not isinstance(
        qualification,
        CVPerformanceEnvironmentQualificationRecord,
    ):
        raise TypeError("qualification must be a typed qualification record")
    if not isinstance(environment, CVPerformanceEnvironmentRecord):
        raise TypeError("environment must be a typed environment record")
    expected = (
        environment.record_id,
        performance_environment_record_digest(environment),
        environment.workload_profile.capability_id,
        performance_profile_digest(environment.host_profile),
        performance_profile_digest(environment.workload_profile),
        environment.build_profile_manifest_digest,
    )
    actual = (
        qualification.environment_record_id,
        qualification.environment_record_digest,
        qualification.capability_key,
        qualification.host_profile_digest,
        qualification.workload_profile_digest,
        qualification.build_profile_manifest_digest,
    )
    if actual != expected:
        raise ValueError(
            "environment qualification does not match its observation"
        )


def canonical_performance_environment_qualification_bytes(
    record: CVPerformanceEnvironmentQualificationRecord | Mapping[str, Any],
) -> bytes:
    normalized = (
        record
        if isinstance(record, CVPerformanceEnvironmentQualificationRecord)
        else CVPerformanceEnvironmentQualificationRecord.from_mapping(record)
    )
    return _canonical_bytes(normalized.to_dict()) + b"\n"


def decode_performance_environment_qualification_bytes(
    raw: bytes,
) -> CVPerformanceEnvironmentQualificationRecord:
    encoded = bytes(raw or b"")
    if (
        not encoded
        or len(encoded)
        > CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_MAX_BYTES
    ):
        raise ValueError(
            "environment qualification bytes violate their bound"
        )
    try:
        payload = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            "environment qualification is not valid UTF-8 JSON"
        ) from exc
    record = CVPerformanceEnvironmentQualificationRecord.from_mapping(payload)
    if canonical_performance_environment_qualification_bytes(record) != encoded:
        raise ValueError("environment qualification is not canonical")
    return record


@dataclass(frozen=True, slots=True)
class CVPerformanceEnvironmentQualificationReadResult:
    status: CVPerformanceEnvironmentQualificationReadStatus
    requested_ref: str
    record: CVPerformanceEnvironmentQualificationRecord | None = None
    issue_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        status = (
            self.status
            if isinstance(
                self.status,
                CVPerformanceEnvironmentQualificationReadStatus,
            )
            else CVPerformanceEnvironmentQualificationReadStatus(
                str(self.status)
            )
        )
        requested = normalize_performance_environment_qualification_ref(
            self.requested_ref
        )
        issues = tuple(
            dict.fromkeys(
                _text(item, "issue_codes item")
                for item in self.issue_codes
            )
        )
        if status is CVPerformanceEnvironmentQualificationReadStatus.AVAILABLE:
            if not isinstance(
                self.record,
                CVPerformanceEnvironmentQualificationRecord,
            ) or issues:
                raise ValueError(
                    "available qualification read needs one record and no issues"
                )
        elif self.record is not None or not issues:
            raise ValueError(
                "unavailable/failed qualification read needs issues only"
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "requested_ref", requested)
        object.__setattr__(self, "issue_codes", issues)


def read_performance_environment_qualification_path(
    path: str | Path,
    *,
    expected_ref: str,
) -> CVPerformanceEnvironmentQualificationReadResult:
    requested = normalize_performance_environment_qualification_ref(
        expected_ref
    )
    target = Path(path)
    try:
        if not target.exists():
            return CVPerformanceEnvironmentQualificationReadResult(
                status=(
                    CVPerformanceEnvironmentQualificationReadStatus.UNAVAILABLE
                ),
                requested_ref=requested,
                issue_codes=(
                    "performance.environment_qualification_unavailable",
                ),
            )
        if (
            not target.is_file()
            or target.stat().st_size
            > CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_MAX_BYTES
        ):
            raise ValueError("qualification artifact is not a bounded file")
        record = decode_performance_environment_qualification_bytes(
            target.read_bytes()
        )
        if record.record_ref != requested:
            return CVPerformanceEnvironmentQualificationReadResult(
                status=CVPerformanceEnvironmentQualificationReadStatus.FAILED,
                requested_ref=requested,
                issue_codes=(
                    "performance.environment_qualification_ref_mismatch",
                ),
            )
        return CVPerformanceEnvironmentQualificationReadResult(
            status=CVPerformanceEnvironmentQualificationReadStatus.AVAILABLE,
            requested_ref=requested,
            record=record,
        )
    except OSError:
        issues = ("performance.environment_qualification_read_failed",)
    except (TypeError, ValueError):
        issues = ("performance.environment_qualification_integrity_failed",)
    return CVPerformanceEnvironmentQualificationReadResult(
        status=CVPerformanceEnvironmentQualificationReadStatus.FAILED,
        requested_ref=requested,
        issue_codes=issues,
    )


__all__ = [
    "CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_JSON_ROLE",
    "CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_MAX_BYTES",
    "CV_PERFORMANCE_ENVIRONMENT_QUALIFICATION_SCHEMA_VERSION",
    "CV_PERFORMANCE_ENVIRONMENT_QUALIFIED",
    "CVPerformanceEnvironmentQualificationReadResult",
    "CVPerformanceEnvironmentQualificationReadStatus",
    "CVPerformanceEnvironmentQualificationRecord",
    "CVPerformanceEnvironmentQualificationScope",
    "CVPerformanceEnvironmentQualificationValidity",
    "canonical_performance_environment_qualification_bytes",
    "canonical_performance_environment_record_bytes",
    "decode_performance_environment_qualification_bytes",
    "normalize_performance_environment_qualification_ref",
    "performance_environment_record_digest",
    "read_performance_environment_qualification_path",
    "validate_environment_qualification_binding",
]
