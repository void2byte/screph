"""Shared policy adapter for synthetic DEV-reference environment decisions."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json

import cv2
import numpy as np

from screen_selector.cv.performance_profiles import (
    CVPerformanceEnvironmentRecord,
    CVPerformanceHostProfile,
    CVPerformanceWorkloadProfile,
    build_performance_environment_record,
    performance_profile_digest,
)
from screen_selector.cv.performance_qualification import (
    CVPerformanceEnvironmentQualificationRecord,
    CVPerformanceEnvironmentQualificationScope,
    CVPerformanceEnvironmentQualificationValidity,
    performance_environment_record_digest,
    validate_environment_qualification_binding,
)
from screen_selector.cv.quality.benchmark import CVQualityBenchmarkBaseline


SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE = (
    "idle_controlled.synthetic_accuracy.v1"
)
SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE = "full"


def _text(value: object, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required")
    return normalized


def _utc(value: object, field_name: str) -> datetime:
    normalized = _text(value, field_name)
    try:
        parsed = datetime.fromisoformat(
            normalized.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError(f"{field_name} must be ISO-8601 UTC") from exc
    if (
        parsed.tzinfo is None
        or parsed.utcoffset() != timezone.utc.utcoffset(parsed)
    ):
        raise ValueError(f"{field_name} must use UTC")
    return parsed.astimezone(timezone.utc)


def synthetic_opencv_numpy_runtime_identity_refs() -> tuple[str, ...]:
    return (
        f"numpy:{np.__version__}",
        f"opencv:{cv2.__version__}",
    )


def synthetic_dev_reference_settings_digest(
    value: Mapping[str, object],
) -> str:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class SyntheticDevReferenceEnvironmentPolicy:
    label: str
    capability_key: str
    environment_profile_ref: str
    qualification_policy_ref: str
    workload_builder: Callable[[str], CVPerformanceWorkloadProfile]
    runtime_identity_refs: tuple[str, ...]
    build_profile: str = SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE
    background_load_profile: str = (
        SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
    )

    def __post_init__(self) -> None:
        for name in (
            "label",
            "capability_key",
            "environment_profile_ref",
            "qualification_policy_ref",
            "build_profile",
            "background_load_profile",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        if "non_release_non_ci" not in self.environment_profile_ref:
            raise ValueError(
                "synthetic DEV environment profile must remain non-release"
            )
        if not callable(self.workload_builder):
            raise TypeError("workload_builder must be callable")
        runtime_refs = tuple(
            dict.fromkeys(
                _text(item, "runtime_identity_refs item")
                for item in self.runtime_identity_refs
            )
        )
        if not runtime_refs:
            raise ValueError("runtime_identity_refs must not be empty")
        object.__setattr__(self, "runtime_identity_refs", runtime_refs)

    def workload(self) -> CVPerformanceWorkloadProfile:
        workload = self.workload_builder(self.capability_key)
        if not isinstance(workload, CVPerformanceWorkloadProfile):
            raise TypeError("workload_builder must return a typed workload")
        return workload


def build_synthetic_dev_reference_environment_observation(
    policy: SyntheticDevReferenceEnvironmentPolicy,
    host_profile: CVPerformanceHostProfile,
    capability_key: str,
    *,
    record_id: str,
    captured_at_utc: str,
    build_profile_manifest_bytes: bytes,
) -> CVPerformanceEnvironmentRecord:
    if not isinstance(policy, SyntheticDevReferenceEnvironmentPolicy):
        raise TypeError("policy must be a synthetic DEV environment policy")
    if not isinstance(host_profile, CVPerformanceHostProfile):
        raise TypeError("host_profile must be a typed performance host profile")
    if _text(capability_key, "capability_key") != policy.capability_key:
        raise ValueError(
            f"{policy.label} DEV reference capability identity drifted"
        )
    return build_performance_environment_record(
        record_id=record_id,
        captured_at_utc=captured_at_utc,
        host_profile=host_profile,
        workload_profile=policy.workload(),
        build_profile_manifest_bytes=build_profile_manifest_bytes,
    )


def issue_synthetic_dev_reference_environment_qualification(
    policy: SyntheticDevReferenceEnvironmentPolicy,
    environment: CVPerformanceEnvironmentRecord,
    *,
    build_profile_manifest_bytes: bytes,
    issued_at_utc: str,
    valid_from_utc: str,
    valid_until_utc: str,
    owner_ref: str,
    reviewer_refs: Iterable[str],
    supersedes_record_ref: str = "",
) -> CVPerformanceEnvironmentQualificationRecord:
    if not isinstance(policy, SyntheticDevReferenceEnvironmentPolicy):
        raise TypeError("policy must be a synthetic DEV environment policy")
    if not isinstance(environment, CVPerformanceEnvironmentRecord):
        raise TypeError("environment must be a typed environment record")
    verified = CVPerformanceEnvironmentRecord.from_dict(
        environment.to_dict(),
        expected_build_profile_manifest_bytes=build_profile_manifest_bytes,
    )
    if verified != environment:
        raise ValueError("environment strict readback changed its identity")
    if environment.workload_profile != policy.workload():
        raise ValueError(
            "DEV reference environment needs the exact "
            f"{policy.label} workload"
        )
    host = environment.host_profile
    if host.os_family != "Windows":
        raise ValueError("DEV reference environment must be Windows")
    if host.build_profile != policy.build_profile:
        raise ValueError(
            f"{policy.label} DEV reference build profile mismatch"
        )
    if host.background_load_profile != policy.background_load_profile:
        raise ValueError(
            "DEV reference environment background load is not controlled"
        )
    code_identity = host.code_identity.lower()
    if "dirty" in code_identity or "unknown" in code_identity:
        raise ValueError(
            "DEV reference environment needs a clean code identity"
        )
    if _utc(issued_at_utc, "issued_at_utc") < _utc(
        environment.captured_at_utc,
        "captured_at_utc",
    ):
        raise ValueError("environment qualification predates its observation")
    return CVPerformanceEnvironmentQualificationRecord(
        environment_record_id=environment.record_id,
        environment_record_digest=(
            performance_environment_record_digest(environment)
        ),
        environment_profile_ref=policy.environment_profile_ref,
        capability_key=environment.workload_profile.capability_id,
        host_profile_digest=performance_profile_digest(host),
        workload_profile_digest=performance_profile_digest(
            environment.workload_profile
        ),
        build_profile_manifest_digest=(
            environment.build_profile_manifest_digest
        ),
        qualification_scope=(
            CVPerformanceEnvironmentQualificationScope
            .DEV_REFERENCE_ACCURACY_ONLY
        ),
        qualification_policy_ref=policy.qualification_policy_ref,
        runtime_identity_refs=policy.runtime_identity_refs,
        issued_at_utc=issued_at_utc,
        valid_from_utc=valid_from_utc,
        valid_until_utc=valid_until_utc,
        owner_ref=owner_ref,
        reviewer_refs=tuple(reviewer_refs),
        supersedes_record_ref=supersedes_record_ref,
    )


def validate_synthetic_dev_reference_environment(
    policy: SyntheticDevReferenceEnvironmentPolicy,
    environment: CVPerformanceEnvironmentRecord,
    qualification: CVPerformanceEnvironmentQualificationRecord,
    *,
    build_profile_manifest_bytes: bytes,
    at_utc: str,
) -> None:
    if not isinstance(policy, SyntheticDevReferenceEnvironmentPolicy):
        raise TypeError("policy must be a synthetic DEV environment policy")
    verified = CVPerformanceEnvironmentRecord.from_dict(
        environment.to_dict(),
        expected_build_profile_manifest_bytes=build_profile_manifest_bytes,
    )
    if verified != environment:
        raise ValueError("environment strict readback changed its identity")
    validate_environment_qualification_binding(qualification, environment)
    if environment.workload_profile != policy.workload():
        raise ValueError(
            "environment workload is not exact "
            f"{policy.label} DEV input"
        )
    if (
        qualification.environment_profile_ref
        != policy.environment_profile_ref
        or qualification.qualification_scope
        is not (
            CVPerformanceEnvironmentQualificationScope
            .DEV_REFERENCE_ACCURACY_ONLY
        )
        or qualification.qualification_policy_ref
        != policy.qualification_policy_ref
        or qualification.runtime_identity_refs
        != policy.runtime_identity_refs
    ):
        raise ValueError(
            f"{policy.label} DEV environment qualification scope mismatch"
        )
    if (
        qualification.validity_at(at_utc)
        is not CVPerformanceEnvironmentQualificationValidity.CURRENT
    ):
        raise ValueError(
            f"{policy.label} DEV environment qualification is not current"
        )


def validate_synthetic_dev_reference_evaluation_binding(
    policy: SyntheticDevReferenceEnvironmentPolicy,
    environment: CVPerformanceEnvironmentRecord,
    qualification: CVPerformanceEnvironmentQualificationRecord,
    baseline: CVQualityBenchmarkBaseline,
    *,
    build_profile_manifest_bytes: bytes,
    evaluated_at_utc: str,
    source_capability_key: str,
    code_identity_ref: str,
    build_manifest_ref: str,
    settings_snapshot_ref: str,
) -> None:
    """Validate the shared Plan 42 -> Plan 40 DEV-reference binding.

    Owner-specific adapters still validate their benchmark/metric identities.
    This function centralizes the temporal and execution identity invariants so
    two synthetic evaluators cannot silently drift into different policies.
    """

    if not isinstance(baseline, CVQualityBenchmarkBaseline):
        raise TypeError("baseline must be a typed quality baseline")
    validate_synthetic_dev_reference_environment(
        policy,
        environment,
        qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=evaluated_at_utc,
    )
    capability_identity = environment.workload_profile.capability_id
    if (
        capability_identity != policy.capability_key
        or capability_identity != baseline.capability_key
        or capability_identity
        != _text(source_capability_key, "source_capability_key")
    ):
        raise ValueError(
            f"{policy.label} DEV evaluation capability does not match "
            "environment"
        )
    run_identity = (
        _text(code_identity_ref, "code_identity_ref"),
        _text(build_manifest_ref, "build_manifest_ref").lower(),
        _text(settings_snapshot_ref, "settings_snapshot_ref").lower(),
    )
    environment_identity = (
        environment.host_profile.code_identity,
        environment.build_profile_manifest_digest,
        environment.workload_profile.settings_digest,
    )
    if run_identity != environment_identity:
        raise ValueError(
            f"{policy.label} DEV evaluation identity does not match "
            "environment"
        )
    baseline_identity = (
        baseline.code_identity_ref,
        baseline.build_manifest_ref.lower(),
        baseline.settings_snapshot_ref.lower(),
    )
    if baseline_identity != environment_identity:
        raise ValueError(
            f"{policy.label} DEV baseline identity does not match "
            "environment"
        )
    baseline_captured_at = _utc(
        baseline.captured_at_utc,
        "baseline.captured_at_utc",
    )
    environment_captured_at = _utc(
        environment.captured_at_utc,
        "environment.captured_at_utc",
    )
    evaluation_at = _utc(evaluated_at_utc, "evaluated_at_utc")
    if baseline_captured_at < environment_captured_at:
        raise ValueError(
            f"{policy.label} DEV baseline predates its environment observation"
        )
    if baseline_captured_at > evaluation_at:
        raise ValueError(
            f"{policy.label} DEV baseline postdates the evaluation"
        )


__all__ = [
    "SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE",
    "SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE",
    "SyntheticDevReferenceEnvironmentPolicy",
    "build_synthetic_dev_reference_environment_observation",
    "issue_synthetic_dev_reference_environment_qualification",
    "synthetic_dev_reference_settings_digest",
    "synthetic_opencv_numpy_runtime_identity_refs",
    "validate_synthetic_dev_reference_environment",
    "validate_synthetic_dev_reference_evaluation_binding",
]
