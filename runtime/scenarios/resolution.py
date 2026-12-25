"""Exact, owner-neutral resolution of stored Runtime Scenario inputs."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from typing import Any, Mapping

from runtime.sources import SourceSpec
from runtime.portable_values import freeze_portable_mapping

from .contracts import RuntimeScenarioSpec, RuntimeSubjectRef


class RuntimeScenarioResolutionStatus(str, Enum):
    READY = "ready"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class RuntimeScenarioResolutionIssue:
    code: str
    message: str

    def __post_init__(self) -> None:
        for field_name in ("code", "message"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())


@dataclass(frozen=True, slots=True)
class RuntimeScenarioResolutionContext:
    project_id: str
    project_revision: str
    target_id: str
    target_provider_id: str
    target_version: str
    source: SourceSpec | None
    subjects: tuple[RuntimeSubjectRef, ...]
    configuration: Mapping[str, Any]
    runtime_profile: Mapping[str, Any]

    def __post_init__(self) -> None:
        for field_name in (
            "project_id",
            "project_revision",
            "target_id",
            "target_provider_id",
            "target_version",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())
        if self.source is not None and not isinstance(
            self.source,
            SourceSpec,
        ):
            raise TypeError("source must be a SourceSpec or None")
        subjects = tuple(self.subjects)
        if any(not isinstance(item, RuntimeSubjectRef) for item in subjects):
            raise TypeError("subjects must contain RuntimeSubjectRef values")
        keys = tuple(_subject_key(item) for item in subjects)
        if len(keys) != len(set(keys)):
            raise ValueError("subjects contain duplicate identities")
        object.__setattr__(self, "subjects", subjects)
        for field_name in ("configuration", "runtime_profile"):
            value = getattr(self, field_name)
            if not isinstance(value, Mapping):
                raise TypeError(f"{field_name} must be a mapping")
            object.__setattr__(self, field_name, freeze_portable_mapping(value, field_name))


@dataclass(frozen=True, slots=True)
class RuntimeScenarioResolution:
    scenario: RuntimeScenarioSpec
    status: RuntimeScenarioResolutionStatus
    issues: tuple[RuntimeScenarioResolutionIssue, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.scenario, RuntimeScenarioSpec):
            raise TypeError("scenario must be a RuntimeScenarioSpec")
        object.__setattr__(
            self,
            "status",
            RuntimeScenarioResolutionStatus(self.status),
        )
        issues = tuple(self.issues)
        if any(
            not isinstance(item, RuntimeScenarioResolutionIssue)
            for item in issues
        ):
            raise TypeError(
                "issues must contain RuntimeScenarioResolutionIssue values"
            )
        if self.status is RuntimeScenarioResolutionStatus.READY and issues:
            raise ValueError("ready resolution must not contain issues")
        if self.status is RuntimeScenarioResolutionStatus.UNRESOLVED and not issues:
            raise ValueError("unresolved resolution requires at least one issue")
        object.__setattr__(self, "issues", issues)

    @property
    def ready(self) -> bool:
        return self.status is RuntimeScenarioResolutionStatus.READY


class RuntimeScenarioUnresolvedError(RuntimeError):
    def __init__(self, resolution: RuntimeScenarioResolution) -> None:
        if resolution.ready:
            raise ValueError("cannot raise unresolved error for a ready scenario")
        self.resolution = resolution
        super().__init__(
            "; ".join(
                f"{issue.code}: {issue.message}"
                for issue in resolution.issues
            )
        )


def resolve_runtime_scenario(
    scenario: RuntimeScenarioSpec,
    context: RuntimeScenarioResolutionContext,
) -> RuntimeScenarioResolution:
    if not isinstance(scenario, RuntimeScenarioSpec):
        raise TypeError("scenario must be a RuntimeScenarioSpec")
    if not isinstance(context, RuntimeScenarioResolutionContext):
        raise TypeError("context must be a RuntimeScenarioResolutionContext")
    issues: list[RuntimeScenarioResolutionIssue] = []

    def mismatch(code: str, field_name: str, expected: object, actual: object) -> None:
        issues.append(
            RuntimeScenarioResolutionIssue(
                code=code,
                message=(
                    f"{field_name} mismatch: expected {expected!r}, "
                    f"resolved {actual!r}"
                ),
            )
        )

    for field_name, expected, actual in (
        ("project_id", scenario.project_id, context.project_id),
        ("project_revision", scenario.project_revision, context.project_revision),
        ("target_id", scenario.target_id, context.target_id),
        (
            "target_provider_id",
            scenario.target_provider_id,
            context.target_provider_id,
        ),
        ("target_version", scenario.target_version, context.target_version),
    ):
        if expected != actual:
            mismatch(f"scenario.{field_name}_mismatch", field_name, expected, actual)

    if _exact_value(scenario.source) != _exact_value(context.source):
        mismatch(
            "scenario.source_mismatch",
            "source",
            _source_identity(scenario.source),
            _source_identity(context.source),
        )

    available = {_subject_key(item): item for item in context.subjects}
    for expected in scenario.subjects:
        key = _subject_key(expected)
        actual = available.get(key)
        if actual is None:
            issues.append(
                RuntimeScenarioResolutionIssue(
                    code="scenario.subject_missing",
                    message=(
                        "subject is unavailable: "
                        f"{expected.subject_kind}/{expected.owner_id}/"
                        f"{expected.subject_id}"
                    ),
                )
            )
        elif _exact_value(actual) != _exact_value(expected):
            mismatch(
                "scenario.subject_revision_mismatch",
                f"subject[{expected.subject_id}]",
                _subject_revision(expected),
                _subject_revision(actual),
            )

    if _exact_value(scenario.configuration) != _exact_value(context.configuration):
        mismatch(
            "scenario.configuration_mismatch",
            "configuration",
            dict(scenario.configuration),
            dict(context.configuration),
        )
    if _exact_value(scenario.runtime_profile) != _exact_value(
        context.runtime_profile
    ):
        mismatch(
            "scenario.runtime_profile_mismatch",
            "runtime_profile",
            dict(scenario.runtime_profile),
            dict(context.runtime_profile),
        )

    return RuntimeScenarioResolution(
        scenario=scenario,
        status=(
            RuntimeScenarioResolutionStatus.UNRESOLVED
            if issues
            else RuntimeScenarioResolutionStatus.READY
        ),
        issues=tuple(issues),
    )


def require_resolved_runtime_scenario(
    scenario: RuntimeScenarioSpec,
    context: RuntimeScenarioResolutionContext,
) -> RuntimeScenarioSpec:
    resolution = resolve_runtime_scenario(scenario, context)
    if not resolution.ready:
        raise RuntimeScenarioUnresolvedError(resolution)
    return scenario


def _subject_key(subject: RuntimeSubjectRef) -> tuple[str, str, str]:
    return subject.subject_kind, subject.owner_id, subject.subject_id


def _subject_revision(subject: RuntimeSubjectRef) -> tuple[object, ...]:
    return (
        subject.revision,
        subject.digest,
        subject.schema_version,
        _exact_value(subject.metadata),
    )


def _source_identity(source: SourceSpec | None) -> object:
    if source is None:
        return None
    return source.source_id, source.kind.value, source.source_ref, source.source_revision


def _exact_value(value: object) -> object:
    """Normalize the JSON data model without semantic fallback or coercion."""

    if isinstance(value, Enum):
        return value.value
    if value is None or type(value) in {str, bool, int, float}:
        return value
    if isinstance(value, Mapping):
        return tuple(
            (key, _exact_value(item))
            for key, item in sorted(value.items())
        )
    if isinstance(value, (tuple, list)):
        return tuple(_exact_value(item) for item in value)
    if is_dataclass(value):
        return tuple(
            (item.name, _exact_value(getattr(value, item.name)))
            for item in fields(value)
        )
    raise TypeError(
        f"scenario exact value contains unsupported {type(value).__name__}"
    )


__all__ = [
    "RuntimeScenarioResolution",
    "RuntimeScenarioResolutionContext",
    "RuntimeScenarioResolutionIssue",
    "RuntimeScenarioResolutionStatus",
    "RuntimeScenarioUnresolvedError",
    "require_resolved_runtime_scenario",
    "resolve_runtime_scenario",
]
