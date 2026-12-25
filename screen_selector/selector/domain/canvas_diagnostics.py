"""Qt-free result and diagnostic taxonomy for public Canvas operations."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Generic, Mapping, TypeVar


class CanvasIssueCategory(StrEnum):
    USER_REJECTION = "user_rejection"
    STALE_INPUT = "stale_input"
    MISSING_CAPABILITY = "missing_capability"
    RECOVERABLE_RUNTIME = "recoverable_runtime"
    INVARIANT_VIOLATION = "invariant_violation"


class CanvasIssueCode(StrEnum):
    """Codes shared by every layer that can reject the same Canvas command."""

    WORKSPACE_LAYOUT_UNSUPPORTED = "canvas_workspace_layout_unsupported"
    WORKSPACE_LAYOUT_REJECTED = "canvas_workspace_layout_rejected"
    WORKSPACE_PANE_MISSING = "canvas_workspace_pane_missing"
    WORKSPACE_ACTIVATION_REJECTED = "canvas_workspace_activation_rejected"
    WORKSPACE_PRIMARY_PANE_CLOSE_REJECTED = (
        "canvas_workspace_primary_pane_close_rejected"
    )
    WORKSPACE_PANE_CLOSE_REJECTED = "canvas_workspace_pane_close_rejected"
    PRESENTATION_MISSING = "canvas_presentation_missing"
    PRESENTATION_SOURCE_REMOVE_REJECTED = (
        "canvas_presentation_source_remove_rejected"
    )
    PRESENTATION_ASSIGNMENT_REJECTED = (
        "canvas_presentation_assignment_rejected"
    )
    GESTURE_FINALIZE_REJECTED = "canvas_gesture_finalize_rejected"


@dataclass(frozen=True, slots=True)
class CanvasIssue:
    code: str
    message: str
    category: CanvasIssueCategory = CanvasIssueCategory.RECOVERABLE_RUNTIME
    context: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        code = str(self.code or "").strip()
        if not code:
            raise ValueError("Canvas issue code is required.")
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "message", str(self.message or code))
        object.__setattr__(self, "category", CanvasIssueCategory(self.category))
        object.__setattr__(
            self,
            "context",
            MappingProxyType(
                {str(key): value for key, value in dict(self.context or {}).items()}
            ),
        )


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class CanvasOperationResult(Generic[T]):
    succeeded: bool
    value: T | None = None
    issues: tuple[CanvasIssue, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "succeeded", bool(self.succeeded))
        object.__setattr__(self, "issues", tuple(self.issues or ()))
        if not self.succeeded and not self.issues:
            raise ValueError("A failed Canvas operation requires an issue.")

    def __bool__(self) -> bool:
        raise TypeError("Use CanvasOperationResult.ok instead of truth testing.")

    @property
    def ok(self) -> bool:
        return self.succeeded

    @property
    def degraded(self) -> bool:
        return self.succeeded and bool(self.issues)

    @property
    def primary_issue(self) -> CanvasIssue | None:
        return self.issues[0] if self.issues else None

    @classmethod
    def success(
        cls,
        value: T | None = None,
        *,
        issues: tuple[CanvasIssue, ...] = (),
    ) -> "CanvasOperationResult[T]":
        return cls(True, value, tuple(issues))

    @classmethod
    def failure(
        cls,
        issue: CanvasIssue,
        *,
        issues: tuple[CanvasIssue, ...] = (),
    ) -> "CanvasOperationResult[T]":
        return cls(False, None, (issue, *tuple(issues)))


class CanvasOperationFailure(RuntimeError):
    """Carry one operation issue through an internal atomic boundary."""

    def __init__(self, issue: CanvasIssue) -> None:
        super().__init__(issue.message)
        self.issue = issue
        self.code = issue.code
        self.context = dict(issue.context)


class CanvasOperationRejected(CanvasOperationFailure):
    """Typed control flow for an expected refusal inside an atomic command."""

    def __init__(self, issue: CanvasIssue) -> None:
        if issue.category is CanvasIssueCategory.INVARIANT_VIOLATION:
            raise ValueError("Invariant violations are not expected rejections.")
        super().__init__(issue)


def canvas_issue(
    code: CanvasIssueCode | str,
    message: str,
    category: CanvasIssueCategory,
    /,
    **context: Any,
) -> CanvasIssue:
    """Build a normalized issue without duplicating mapping boilerplate."""

    return CanvasIssue(
        code=str(code),
        message=message,
        category=category,
        context=context,
    )


def canvas_operation_succeeded(outcome: object) -> bool:
    """Read a result explicitly while tolerating pre-contract test doubles."""

    if isinstance(outcome, CanvasOperationResult):
        return outcome.ok
    return outcome is not False
