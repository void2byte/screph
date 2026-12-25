from __future__ import annotations

from dataclasses import dataclass, field
from importlib.util import find_spec

from ..settings import TimelineModuleSettings
from .host_context import TimelineHostContext


@dataclass(frozen=True, slots=True)
class TimelineRuntimeValidationIssue:
    code: str
    message: str
    details: str = ""


@dataclass(frozen=True, slots=True)
class TimelineRuntimeValidationReport:
    implementation: str
    issues: tuple[TimelineRuntimeValidationIssue, ...] = field(default_factory=tuple)

    @property
    def is_valid(self) -> bool:
        return not self.issues

    @property
    def summary(self) -> str:
        if self.is_valid:
            return "Advanced timeline runtime validation passed."
        return self.issues[0].message

    def details_text(self) -> str:
        if self.is_valid:
            return self.summary
        lines = [issue.message for issue in self.issues]
        for issue in self.issues:
            if issue.details:
                lines.append(issue.details)
        return "\n".join(lines)

    @classmethod
    def ok(cls, implementation: str = "advanced") -> "TimelineRuntimeValidationReport":
        return cls(implementation=implementation)

    @classmethod
    def from_runtime_error(
        cls,
        message: str,
        implementation: str = "advanced",
    ) -> "TimelineRuntimeValidationReport":
        return cls(
            implementation=implementation,
            issues=(
                TimelineRuntimeValidationIssue(
                    code="advanced_timeline_startup_failed",
                    message="Advanced timeline failed to initialize.",
                    details=str(message or "").strip(),
                ),
            ),
        )


def validate_advanced_timeline_runtime(
    context: TimelineHostContext,
    settings: TimelineModuleSettings,
) -> TimelineRuntimeValidationReport:
    if settings.normalized_implementation() != "advanced":
        return TimelineRuntimeValidationReport.ok(
            implementation=settings.normalized_implementation()
        )

    issues: list[TimelineRuntimeValidationIssue] = []

    if find_spec("pyqtgraph") is None:
        issues.append(
            TimelineRuntimeValidationIssue(
                code="missing_pyqtgraph",
                message="Advanced timeline requires the optional dependency 'pyqtgraph'.",
                details=(
                    "The pyqtgraph-only selection path cannot start without it. "
                    "Install 'pyqtgraph' in the current environment or switch the "
                    "timeline implementation back to legacy explicitly."
                ),
            )
        )

    if context.parent_widget is None:
        issues.append(
            TimelineRuntimeValidationIssue(
                code="missing_parent_widget",
                message="Advanced timeline requires a valid parent widget for initialization.",
            )
        )

    return TimelineRuntimeValidationReport(
        implementation="advanced",
        issues=tuple(issues),
    )
