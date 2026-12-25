"""Structured settings issue reporting."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable

logger = logging.getLogger(__name__)


class SettingsIssueSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


@dataclass(frozen=True)
class SettingsIssue:
    key: str
    message: str
    severity: SettingsIssueSeverity | str = SettingsIssueSeverity.ERROR
    owner: str = ""
    store: str = ""
    path: str = ""
    reason: str = ""
    details: str = ""
    fallback_value: Any = None
    user_action: str = ""
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def as_dict(self, *, redact_fallback: bool = False) -> dict[str, Any]:
        fallback_value = "***" if redact_fallback else self.fallback_value
        severity = (
            self.severity.value
            if isinstance(self.severity, Enum)
            else self.severity
        )
        return {
            "key": self.key,
            "message": self.message,
            "severity": str(severity),
            "owner": self.owner,
            "store": self.store,
            "path": self.path,
            "reason": self.reason,
            "details": self.details,
            "fallback_value": fallback_value,
            "user_action": self.user_action,
            "timestamp": self.timestamp,
        }


IssueHandler = Callable[[SettingsIssue], None]


class SettingsIssueReporter:
    """Collects, logs, and fans out settings issues."""

    def __init__(self) -> None:
        self._issues: list[SettingsIssue] = []
        self._handlers: list[IssueHandler] = []
        self._generation = 0

    @property
    def generation(self) -> int:
        """Clearing diagnostics starts a new observation period."""
        return self._generation

    def add_handler(self, handler: IssueHandler) -> None:
        if handler not in self._handlers:
            self._handlers.append(handler)

    def remove_handler(self, handler: IssueHandler) -> None:
        if handler in self._handlers:
            self._handlers.remove(handler)

    def report(self, issue: SettingsIssue) -> SettingsIssue:
        self._issues.append(issue)
        self._log(issue)
        for handler in list(self._handlers):
            try:
                handler(issue)
            except Exception:
                logger.exception(
                    "Settings issue handler failed for key=%s",
                    issue.key,
                )
        return issue

    def _log(self, issue: SettingsIssue) -> None:
        severity = str(
            issue.severity.value
            if isinstance(issue.severity, Enum)
            else issue.severity
        ).lower()
        log = logger.error
        if severity == SettingsIssueSeverity.INFO.value:
            log = logger.info
        elif severity == SettingsIssueSeverity.WARNING.value:
            log = logger.warning
        elif severity == SettingsIssueSeverity.CRITICAL.value:
            log = logger.critical

        log(
            "Settings issue key=%s owner=%s store=%s path=%s "
            "reason=%s message=%s details=%s",
            issue.key,
            issue.owner,
            issue.store,
            issue.path,
            issue.reason,
            issue.message,
            issue.details,
        )

    def issues(self) -> list[SettingsIssue]:
        return list(self._issues)

    def clear(self) -> None:
        self._issues.clear()
        self._generation += 1


_default_reporter = SettingsIssueReporter()


def get_settings_issue_reporter() -> SettingsIssueReporter:
    return _default_reporter


def report_settings_issue(issue: SettingsIssue) -> SettingsIssue:
    return _default_reporter.report(issue)
