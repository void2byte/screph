"""Exact runtime scenario, assertion and report contracts.

These value objects define reproducible identity and evidence links. They do
not own project persistence or evaluate domain-specific assertions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Mapping

from runtime.inspection.contracts import ArtifactPayloadRef, RuntimeChannelDescriptor
from runtime.portable_values import freeze_portable_mapping
from runtime.sources.contracts import SourceSpec

SCENARIO_CONTRACT_VERSION = "1.0"


class RuntimeScenarioError(ValueError):
    """Base error for runtime scenario/report contracts."""


class ScenarioContractError(RuntimeScenarioError):
    """A scenario/report value object is malformed or inconsistent."""


class RuntimeSessionStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    CANCELLED = "cancelled"
    PREVIEW_ONLY = "preview_only"


class RuntimeAssertionStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    NOT_RUN = "not_run"


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ScenarioContractError(f"{field_name} must be a non-empty string")
    return value.strip()


def _optional_text(value: object | None, field_name: str) -> str | None:
    if value is None:
        return None
    return _required_text(value, field_name)


def _mapping_copy(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    return freeze_portable_mapping(value, field_name, error_type=ScenarioContractError)


def _utc_datetime(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ScenarioContractError(f"{field_name} must be timezone-aware")
    return value


@dataclass(frozen=True, slots=True)
class RuntimeSubjectRef:
    """Exact pipeline/model/code/training subject used by a session."""

    subject_kind: str
    owner_id: str
    subject_id: str
    revision: str
    digest: str
    schema_version: str
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in (
            "subject_kind",
            "owner_id",
            "subject_id",
            "revision",
            "digest",
            "schema_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "metadata", _mapping_copy(self.metadata, "metadata")
        )


@dataclass(frozen=True, slots=True)
class RuntimeAssertionSpec:
    """Versioned assertion request evaluated by its declared owner."""

    assertion_id: str
    owner_id: str
    assertion_type: str
    version: str
    expected: Mapping[str, Any]
    channel_id: str | None = None
    scope: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in (
            "assertion_id",
            "owner_id",
            "assertion_type",
            "version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "channel_id", _optional_text(self.channel_id, "channel_id")
        )
        expected = _mapping_copy(self.expected, "expected")
        if not expected:
            raise ScenarioContractError("expected must not be empty")
        object.__setattr__(self, "expected", expected)
        object.__setattr__(self, "scope", _mapping_copy(self.scope, "scope"))


@dataclass(frozen=True, slots=True)
class RuntimeScenarioSpec:
    """Project-bound exact input, target, subjects and expectations."""

    scenario_id: str
    project_id: str
    project_revision: str
    target_id: str
    target_provider_id: str
    target_version: str
    source: SourceSpec | None
    subjects: tuple[RuntimeSubjectRef, ...]
    assertions: tuple[RuntimeAssertionSpec, ...]
    configuration: Mapping[str, Any] = field(default_factory=dict)
    runtime_profile: Mapping[str, Any] = field(default_factory=dict)
    safety_policy: Mapping[str, Any] = field(default_factory=dict)
    budgets: Mapping[str, Any] = field(default_factory=dict)
    evidence_policy: Mapping[str, Any] = field(default_factory=dict)
    retention_policy: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = SCENARIO_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "scenario_id",
            "project_id",
            "project_revision",
            "target_id",
            "target_provider_id",
            "target_version",
            "schema_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        if self.source is not None and not isinstance(
            self.source,
            SourceSpec,
        ):
            raise ScenarioContractError(
                "source must be a SourceSpec or None"
            )
        subjects = tuple(self.subjects)
        subject_keys = [
            (subject.subject_kind, subject.owner_id, subject.subject_id)
            for subject in subjects
        ]
        if not subjects:
            raise ScenarioContractError("scenario requires at least one subject")
        if len(subject_keys) != len(set(subject_keys)):
            raise ScenarioContractError("scenario subjects contain duplicates")
        assertions = tuple(self.assertions)
        assertion_ids = [assertion.assertion_id for assertion in assertions]
        if not assertions:
            raise ScenarioContractError(
                "Scenario Test requires at least one assertion; use Preview otherwise"
            )
        if len(assertion_ids) != len(set(assertion_ids)):
            raise ScenarioContractError("scenario assertions contain duplicate IDs")
        object.__setattr__(self, "subjects", subjects)
        object.__setattr__(self, "assertions", assertions)
        for field_name in (
            "configuration",
            "runtime_profile",
            "safety_policy",
            "budgets",
            "evidence_policy",
            "retention_policy",
        ):
            object.__setattr__(
                self,
                field_name,
                _mapping_copy(getattr(self, field_name), field_name),
            )


@dataclass(frozen=True, slots=True)
class RuntimeAssertionOutcome:
    assertion_id: str
    owner_id: str
    status: RuntimeAssertionStatus
    reason: str
    evidence_refs: tuple[ArtifactPayloadRef, ...] = ()
    diagnostics: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in ("assertion_id", "owner_id", "reason"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        try:
            status = RuntimeAssertionStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise ScenarioContractError(
                f"unknown assertion status: {self.status}"
            ) from exc
        evidence_refs = tuple(self.evidence_refs)
        if any(not isinstance(ref, ArtifactPayloadRef) for ref in evidence_refs):
            raise ScenarioContractError(
                "evidence_refs must contain ArtifactPayloadRef values"
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "evidence_refs", evidence_refs)
        object.__setattr__(
            self, "diagnostics", _mapping_copy(self.diagnostics, "diagnostics")
        )


@dataclass(frozen=True, slots=True)
class RuntimeSessionReport:
    """Immutable receipt/evidence index; domain results stay in owner stores."""

    report_id: str
    session_id: str
    target_id: str
    target_provider_id: str
    target_version: str
    status: RuntimeSessionStatus
    started_at: datetime
    finished_at: datetime
    scenario_id: str | None = None
    source_id: str | None = None
    subject_refs: tuple[RuntimeSubjectRef, ...] = ()
    channels: tuple[RuntimeChannelDescriptor, ...] = ()
    assertion_outcomes: tuple[RuntimeAssertionOutcome, ...] = ()
    evidence_refs: tuple[ArtifactPayloadRef, ...] = ()
    source_statistics: Mapping[str, Any] = field(default_factory=dict)
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = SCENARIO_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "report_id",
            "session_id",
            "target_id",
            "target_provider_id",
            "target_version",
            "schema_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        try:
            status = RuntimeSessionStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise ScenarioContractError(
                f"unknown runtime session status: {self.status}"
            ) from exc
        started = _utc_datetime(self.started_at, "started_at")
        finished = _utc_datetime(self.finished_at, "finished_at")
        if finished < started:
            raise ScenarioContractError("finished_at must not precede started_at")
        scenario_id = _optional_text(self.scenario_id, "scenario_id")
        source_id = _optional_text(self.source_id, "source_id")
        subject_refs = tuple(self.subject_refs)
        channels = tuple(self.channels)
        outcomes = tuple(self.assertion_outcomes)
        evidence_refs = tuple(self.evidence_refs)
        if any(not isinstance(ref, RuntimeSubjectRef) for ref in subject_refs):
            raise ScenarioContractError("subject_refs contains an invalid value")
        if any(not isinstance(channel, RuntimeChannelDescriptor) for channel in channels):
            raise ScenarioContractError("channels contains an invalid value")
        if any(not isinstance(item, RuntimeAssertionOutcome) for item in outcomes):
            raise ScenarioContractError("assertion_outcomes contains an invalid value")
        if any(not isinstance(ref, ArtifactPayloadRef) for ref in evidence_refs):
            raise ScenarioContractError("evidence_refs contains an invalid value")
        if status in {RuntimeSessionStatus.PASSED, RuntimeSessionStatus.FAILED}:
            if scenario_id is None or not outcomes:
                raise ScenarioContractError(
                    "passed/failed report requires scenario_id and assertion outcomes"
                )
        if status is RuntimeSessionStatus.PASSED and any(
            outcome.status is not RuntimeAssertionStatus.PASSED
            for outcome in outcomes
        ):
            raise ScenarioContractError(
                "passed report requires every assertion outcome to pass"
            )
        if status is RuntimeSessionStatus.FAILED and not any(
            outcome.status in {
                RuntimeAssertionStatus.FAILED,
                RuntimeAssertionStatus.ERROR,
            }
            for outcome in outcomes
        ):
            raise ScenarioContractError(
                "failed report requires a failed or error assertion outcome"
            )
        if status is RuntimeSessionStatus.PREVIEW_ONLY and outcomes:
            raise ScenarioContractError(
                "preview_only report must not contain assertion outcomes"
            )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "started_at", started)
        object.__setattr__(self, "finished_at", finished)
        object.__setattr__(self, "scenario_id", scenario_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "subject_refs", subject_refs)
        object.__setattr__(self, "channels", channels)
        object.__setattr__(self, "assertion_outcomes", outcomes)
        object.__setattr__(self, "evidence_refs", evidence_refs)
        object.__setattr__(
            self,
            "source_statistics",
            _mapping_copy(self.source_statistics, "source_statistics"),
        )
        object.__setattr__(
            self, "diagnostics", _mapping_copy(self.diagnostics, "diagnostics")
        )


__all__ = [
    "SCENARIO_CONTRACT_VERSION",
    "RuntimeAssertionOutcome",
    "RuntimeAssertionSpec",
    "RuntimeAssertionStatus",
    "RuntimeScenarioError",
    "RuntimeScenarioSpec",
    "RuntimeSessionReport",
    "RuntimeSessionStatus",
    "RuntimeSubjectRef",
    "ScenarioContractError",
]
