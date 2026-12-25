"""Typed settings primitives for Screph.

This package is intentionally small and compatibility-friendly. Existing
SettingsManager code can adopt it incrementally while legacy stores keep
working.
"""

from .issues import (
    SettingsIssue,
    SettingsIssueReporter,
    SettingsIssueSeverity,
    get_settings_issue_reporter,
    report_settings_issue,
)
from .access_boundary import (
    CommitOutcome,
    one_commit,
    DEFAULT_SETTINGS_MANAGER_PATH,
    SettingsAccessBoundary,
)
from .migrations import SettingsMigration, SettingsMigrationRunner
from .registry import SettingsProvider, SettingsRegistry
from .schema import (
    FallbackPolicy,
    SettingSpec,
    SettingsScope,
    SettingsValidationError,
)
from .service import SettingsService
from .stores import InMemorySettingsStore, JsonSettingsStore

__all__ = [
    "CommitOutcome",
    "FallbackPolicy",
    "DEFAULT_SETTINGS_MANAGER_PATH",
    "InMemorySettingsStore",
    "JsonSettingsStore",
    "SettingSpec",
    "SettingsAccessBoundary",
    "SettingsIssue",
    "SettingsIssueReporter",
    "SettingsIssueSeverity",
    "SettingsMigration",
    "SettingsMigrationRunner",
    "SettingsProvider",
    "SettingsRegistry",
    "SettingsScope",
    "SettingsService",
    "SettingsValidationError",
    "get_settings_issue_reporter",
    "one_commit",
    "report_settings_issue",
]
