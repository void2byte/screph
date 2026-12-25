"""Project storage in the data center: managed frame areas, the archive and the private trash.

The owner is the standalone ``screph_storage`` library with its settings page "Project storage" (DATA-P01:
it plans, moves to its trash, compresses, archives and purges by its own rules). The center counts these
surfaces. The one cleanup it offers is the trash: the person's plan and confirmation, executed by the
library batch by batch. Frames and the archive stay ``inventory_only``.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import time
from uuid import uuid4

import screph_storage
from screph_storage import space, trash
from screph_storage.locks import try_lock

from data_privacy_center.cleanup_plans import CleanupPlanClaims
from data_privacy_center.contracts import (
    CleanupAction,
    CleanupCapability,
    CleanupPlan,
    CleanupPlanItem,
    CleanupReceipt,
    DataClass,
    DataScope,
    DataSurfaceDescriptor,
    EnforcementSource,
    RetentionPolicy,
)
from data_privacy_center.filesystem_inventory import FilesystemInventoryProvider, FilesystemSurface

PROVIDER_ID = "project_storage_data"
TRASH_AREA_ID = "project.storage.trash"
_PLAN_TTL_S = 300.0
logger = logging.getLogger(__name__)


def declared_projects(extra_roots: tuple[Path, ...] = ()) -> list[screph_storage.ProjectStorage]:
    """Projects with a ``screph-storage.json`` in the machine's projects folder, the given roots and
    the settings' added projects; unreadable settings or declarations are skipped."""
    try:
        settings = screph_storage.load_settings()
    except (OSError, ValueError):
        settings = screph_storage.StorageSettings()
    folders = []
    for root in (screph_storage.projects_dir(), *extra_roots):
        folders += screph_storage.discover_projects(root)
    return _loaded([*folders, *map(Path, settings.projects)])


def _loaded(folders) -> list[screph_storage.ProjectStorage]:
    found, seen = [], set()
    for folder in folders:
        project = screph_storage.load_declaration_safe(folder)
        key = str(folder.absolute()).casefold()
        if project is not None and key not in seen:
            seen.add(key)
            found.append(project)
    return found


def projects_with_trash(declared: list[screph_storage.ProjectStorage]) -> list[screph_storage.ProjectStorage]:
    """Every project whose trash the machine's estimate counts, so that a cleanup offered by its size has
    the same batches to empty: the declared ones, those a launcher keeps elsewhere and the agent dialogues."""
    from ai_agent.chat.session_storage import dialogue_storage
    from ai_agent.chat.workspace_store import default_sessions_root

    return [*_loaded([project.root for project in declared] + space.reported_roots()),
            dialogue_storage(default_sessions_root())]


class ProjectStorageDataProvider(FilesystemInventoryProvider):
    def __init__(self, surfaces: tuple[FilesystemSurface, ...],
                 trash_projects: list[screph_storage.ProjectStorage]) -> None:
        super().__init__(PROVIDER_ID, surfaces)
        self._trash_projects = trash_projects
        self._plans: CleanupPlanClaims[list[tuple[screph_storage.ProjectStorage, dict]]] = CleanupPlanClaims()

    def preview_cleanup(self, area_id: str, policy: RetentionPolicy) -> CleanupPlan:
        """Batches older than the age or beyond the newest ones. The policy's minimum and grace period do not
        apply: the trash is itself what is kept for a while, and the person may want it empty."""
        if area_id != TRASH_AREA_ID or policy.area_id != area_id:
            raise ValueError("Only the trash of project storage can be cleaned here.")
        if policy.action is not CleanupAction.DELETE:
            raise ValueError("Project storage trash supports manual delete only.")
        if policy.max_age_days is None and policy.max_items is None:
            raise ValueError("At least one trash limit is required.")
        now = time.time()
        rows = sorted(((project, row) for project in self._trash_projects for row in trash.describe(project, now)),
                      key=lambda item: item[1]["moved_at"], reverse=True)
        chosen = [item for index, item in enumerate(rows)
                  if (policy.max_age_days is not None and now - item[1]["moved_at"] >= policy.max_age_days * 86400)
                  or (policy.max_items is not None and index >= policy.max_items)]
        generation = "sha256:" + hashlib.sha256(json.dumps(
            [[str(project.root), row["batch"], row["files"], row["bytes"]] for project, row in chosen]
        ).encode("utf-8")).hexdigest()
        plan = CleanupPlan(
            plan_id=f"project_storage_trash_{uuid4().hex}", provider_id=self.provider_id, area_id=area_id,
            policy_id=policy.policy_id, policy_revision=policy.revision, inventory_generation=generation,
            digest=generation, expires_at=_iso(now + _PLAN_TTL_S), candidate_count=len(chosen),
            candidate_bytes=sum(row["bytes"] for _, row in chosen),
            items=tuple(CleanupPlanItem(title=project.root.name, created_at=_iso(row["moved_at"]),
                                        byte_count=row["bytes"]) for project, row in chosen))
        self._plans.remember(plan, chosen)
        return plan

    def execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        chosen = self._plans.claim(plan)
        started_at = _iso(time.time())
        removed = removed_bytes = failed = 0
        reasons = []
        for project, planned in chosen:
            stream = try_lock(project.state_path / "lock")
            if stream is None:
                reasons.append("storage_pass_running")
                continue
            with stream:
                now_there = trash.describe(project, only=planned["batch"])
                if [(row["files"], row["bytes"]) for row in now_there] != [(planned["files"], planned["bytes"])]:
                    reasons.append("trash_batch_changed")
                    continue
                result = trash.purge(project, screph_storage.StoragePolicy(), only=planned["batch"])
            if not result["purged_batches"]:
                # Its files are open, or it holds the only good copy of a run whose archive is damaged.
                logger.warning("data_privacy.trash_batch_kept project=%s issues=%s", project.root, result["issues"])
                reasons.append("trash_batch_kept")
                failed += 1
                continue
            removed += 1
            removed_bytes += result["purged_bytes"]
        return CleanupReceipt(
            receipt_id=f"project_storage_trash_receipt_{uuid4().hex}", plan_id=plan.plan_id,
            provider_id=self.provider_id, area_id=plan.area_id, started_at=started_at, completed_at=_iso(time.time()),
            removed_count=removed, removed_bytes=removed_bytes, skipped_count=len(chosen) - removed - failed,
            failed_count=failed, reason_codes=tuple(dict.fromkeys(reasons)))


def _iso(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def build_project_storage_data_provider(extra_roots: tuple[Path, ...] = ()) -> ProjectStorageDataProvider:
    projects = declared_projects(extra_roots)
    with_trash = projects_with_trash(projects)
    frames = DataSurfaceDescriptor(
        area_id="project.storage.frames", title="Project frames under storage rules",
        owner_id=PROVIDER_ID, data_class=DataClass.DIAGNOSTICS, scope=DataScope.PROJECT,
        cleanup_capability=CleanupCapability.INVENTORY_ONLY, enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="project.storage.frames", sensitivity="sensitive",
        description="Run frames and scratch folders that declared projects hand to project storage.")
    trash_area = DataSurfaceDescriptor(
        area_id=TRASH_AREA_ID, title="Project storage trash",
        owner_id=PROVIDER_ID, data_class=DataClass.DIAGNOSTICS, scope=DataScope.PROJECT,
        cleanup_capability=CleanupCapability.MANUAL_CLEANUP, enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key=TRASH_AREA_ID, sensitivity="sensitive", cleanup_age_days=1, minimum_age_days=0,
        description="Files moved aside by project storage; purged after the trash period or by the person's plan.")
    archived = DataSurfaceDescriptor(
        area_id="project.storage.archive", title="Project storage archive",
        owner_id=PROVIDER_ID, data_class=DataClass.DIAGNOSTICS, scope=DataScope.PROJECT,
        cleanup_capability=CleanupCapability.INVENTORY_ONLY, enforcement_source=EnforcementSource.OWNER_MANAGED,
        coverage_key="project.storage.archive", sensitivity="sensitive",
        description="Old runs packed whole by project storage; only an explicit command deletes them.")
    area_roots = tuple((lambda path=project.area_path(area): path)
                       for project in projects for area in project.areas)
    trash_roots = tuple((lambda path=trash.trash_root(project): path) for project in with_trash)
    archive_roots = tuple((lambda path=project.state_path / "archive": path) for project in projects)
    state_roots = tuple((lambda path=project.state_path: path) for project in projects)
    return ProjectStorageDataProvider((
        FilesystemSurface(descriptor=frames, root_resolvers=area_roots, excluded_root_resolvers=state_roots),
        FilesystemSurface(descriptor=archived, root_resolvers=archive_roots),
        FilesystemSurface(descriptor=trash_area, root_resolvers=trash_roots),
    ), with_trash)


__all__ = ["PROVIDER_ID", "TRASH_AREA_ID", "ProjectStorageDataProvider", "build_project_storage_data_provider",
           "declared_projects"]
