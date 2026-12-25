from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping


_COUNT_KEYS = (
    "warnings_count",
    "errors_count",
    "missing_artifacts_count",
    "hash_mismatches_count",
    "read_errors_count",
    "absolute_paths_count",
    "schema_errors_count",
    "consistency_errors_count",
    "coordinate_errors_count",
    "asset_state_errors_count",
)
_LIST_KEYS = (
    "warnings",
    "errors",
    "missing_artifacts",
    "hash_mismatches",
    "read_errors",
    "absolute_paths",
    "schema_errors",
    "consistency_errors",
    "coordinate_errors",
    "asset_state_errors",
)


def report_status(report: Mapping[str, Any] | None) -> str:
    if not isinstance(report, Mapping) or not report:
        return "empty"
    return str(report.get("status") or "unknown")


def report_issue_count(report: Mapping[str, Any] | None) -> int:
    if not isinstance(report, Mapping):
        return 0
    for key in ("issue_count", "issues_count"):
        try:
            direct_value = int(report.get(key) or 0)
        except Exception:
            direct_value = 0
        if direct_value:
            return direct_value
    total = 0
    for key in _COUNT_KEYS:
        try:
            total += int(report.get(key) or 0)
        except Exception:
            continue
    if total:
        return total
    for key in _LIST_KEYS:
        value = report.get(key)
        if isinstance(value, list):
            total += len(value)
    return total


@dataclass(frozen=True)
class DiagnosticsSummary:
    status: str
    issue_count: int
    reports_count: int

    @classmethod
    def from_reports(
        cls,
        reports: Iterable[Mapping[str, Any] | None],
    ) -> "DiagnosticsSummary":
        statuses: list[str] = []
        issue_count = 0
        for report in reports:
            if not isinstance(report, Mapping) or not report:
                continue
            statuses.append(report_status(report))
            issue_count += report_issue_count(report)

        effective_statuses = [item for item in statuses if item not in {"", "empty"}]
        if not effective_statuses:
            status = "empty"
        elif any(item in {"failed", "error"} for item in effective_statuses):
            status = "failed"
        elif any(item == "partial" for item in effective_statuses) or issue_count:
            status = "partial"
        elif any(item == "unknown" for item in effective_statuses):
            status = "unknown"
        else:
            status = "ok"

        return cls(
            status=status,
            issue_count=issue_count,
            reports_count=len(effective_statuses),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "issue_count": int(self.issue_count),
            "reports_count": int(self.reports_count),
        }
