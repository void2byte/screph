"""Versioned settings migrations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, MutableMapping

from .issues import SettingsIssue, SettingsIssueReporter, SettingsIssueSeverity


MigrationFunction = Callable[[MutableMapping[str, Any]], bool | None]


@dataclass(frozen=True)
class SettingsMigration:
    owner: str
    from_version: int
    to_version: int
    description: str
    apply: MigrationFunction


class SettingsMigrationRunner:
    def __init__(
        self,
        migrations: list[SettingsMigration],
        *,
        version_key: str = "_settings.schema_version",
        issue_reporter: SettingsIssueReporter | None = None,
    ) -> None:
        self.migrations = sorted(
            migrations,
            key=lambda item: item.from_version,
        )
        self.version_key = version_key
        self.issue_reporter = issue_reporter

    def run(
        self,
        data: MutableMapping[str, Any],
        current_version: int,
    ) -> int:
        version = int(current_version)
        for migration in self.migrations:
            if migration.from_version != version:
                continue
            changed = bool(migration.apply(data))
            version = migration.to_version
            if self.issue_reporter is not None and changed:
                self.issue_reporter.report(
                    SettingsIssue(
                        key=self.version_key,
                        owner=migration.owner,
                        severity=SettingsIssueSeverity.INFO,
                        message="Settings migration applied.",
                        reason=migration.description,
                    )
                )
        return version
