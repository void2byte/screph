from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


PROJECT_KIND_CANONICAL = "canonical_project"
PROJECT_KIND_AUTOSAVE = "autosave"
PROJECT_KIND_AGENT_EXPORT = "agent_export"
PROJECT_KIND_TREE_MODULE = "tree_module"
PROJECT_KIND_INVALID = "invalid"
PROJECT_KIND_UNKNOWN = "unknown"
PROJECT_KIND_MISSING = "missing"
PROJECT_KIND_WORKSPACE = "workspace"

PROJECT_STATUS_READY = "ready"
PROJECT_STATUS_WARNING = "warning"
PROJECT_STATUS_ERROR = "error"


@dataclass(frozen=True)
class ProjectDiagnostic:
    severity: str
    code: str
    message: str
    path: str = ""
    details: str = ""


@dataclass(frozen=True)
class ProjectEntry:
    path: str
    name: str
    kind: str
    status: str
    issue: str = ""
    json_role: str = ""
    modified_at: str = ""
    relative_path: str = ""
    project_dir: str = ""
    elements_count: int = 0
    edges_count: int = 0
    features_count: int = 0
    feature_matches_count: int = 0
    sequence_experiments_count: int = 0
    tree_modules: tuple[dict[str, Any], ...] = ()
    diagnostics: tuple[ProjectDiagnostic, ...] = ()
    tags: tuple[str, ...] = ()
    notes: str = ""
    base_screenshot_ref: str = ""
    linked_project_path: str = ""
    source: str = "scan"

    @property
    def domain_item_count(self) -> int:
        return sum(
            (
                int(self.elements_count),
                int(self.edges_count),
                int(self.features_count),
                int(self.feature_matches_count),
            )
        )

    @property
    def can_open(self) -> bool:
        openable_kind = self.kind in {PROJECT_KIND_CANONICAL, PROJECT_KIND_AUTOSAVE}
        openable_status = self.status in {
            PROJECT_STATUS_READY,
            PROJECT_STATUS_WARNING,
        }
        has_content = (self.domain_item_count > 0 or self.sequence_experiments_count > 0
                       or bool(self.base_screenshot_ref))
        return openable_kind and openable_status and has_content

    @property
    def open_path(self) -> str:
        if self.can_open:
            return self.path
        linked = str(self.linked_project_path or "").strip()
        if linked and Path(linked).exists():
            return linked
        return ""

    @property
    def is_problem(self) -> bool:
        status_problem = self.status == PROJECT_STATUS_ERROR
        diagnostic_problem = any(
            item.severity in {"error", "warning"} for item in self.diagnostics
        )
        kind_problem = self.kind in {
            PROJECT_KIND_AGENT_EXPORT,
            PROJECT_KIND_TREE_MODULE,
            PROJECT_KIND_INVALID,
            PROJECT_KIND_UNKNOWN,
            PROJECT_KIND_MISSING,
        }
        return status_problem or diagnostic_problem or kind_problem


@dataclass(frozen=True)
class ProjectScanResult:
    root_dir: str
    entries: tuple[ProjectEntry, ...]
    errors: tuple[str, ...] = ()
    next_offset: int | None = None
    total_candidates: int = 0

    @property
    def has_more(self) -> bool:
        return self.next_offset is not None

    @property
    def canonical_entries(self) -> tuple[ProjectEntry, ...]:
        return tuple(
            entry
            for entry in self.entries
            if entry.kind in {PROJECT_KIND_CANONICAL, PROJECT_KIND_AUTOSAVE}
        )

    @property
    def problem_entries(self) -> tuple[ProjectEntry, ...]:
        return tuple(entry for entry in self.entries if entry.is_problem)


@dataclass(frozen=True)
class ProjectMapNode:
    title: str
    kind: str
    status: str = PROJECT_STATUS_READY
    path: str = ""
    detail: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)
    notes: str = ""
    diagnostics: tuple[ProjectDiagnostic, ...] = field(default_factory=tuple)
    children: tuple["ProjectMapNode", ...] = field(default_factory=tuple)
