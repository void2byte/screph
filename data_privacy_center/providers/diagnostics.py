"""Diagnostics inventory with owner-backed log and crash-report cleanup."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import uuid4

from utils.app_paths import get_runtime_file
from utils.crash_retention import (
    CrashReportRetentionPlan,
    execute_crash_report_prune,
    preview_crash_report_prune,
)
from utils.log_retention import (
    LogRetentionPlan,
    execute_rotated_log_prune,
    preview_rotated_log_prune,
)

from data_privacy_center.cleanup_plans import CleanupPlanClaims
from data_privacy_center.contracts import (
    CleanupAction,
    CleanupCapability,
    CleanupPlan,
    CleanupReceipt,
    DataClass,
    DataScope,
    DataSurfaceDescriptor,
    EnforcementSource,
    InventoryRequest,
    InventorySnapshot,
    RetentionPolicy,
)
from data_privacy_center.filesystem_inventory import (
    FilesystemInventoryProvider,
    FilesystemSurface,
)


class DiagnosticsDataProvider:
    provider_id = "diagnostics_data"
    logs_area_id = "diagnostics.logs.global"
    crash_area_id = "diagnostics.crash_reports.global"
    exports_area_id = "diagnostics.exports.global"

    def __init__(
        self,
        *,
        logs_root: str | Path | None = None,
        crash_root: str | Path | None = None,
        diagnostics_root: str | Path | None = None,
    ) -> None:
        self.logs_root = (
            Path(logs_root)
            if logs_root is not None
            else get_runtime_file("logs")
        )
        self.crash_root = (
            Path(crash_root)
            if crash_root is not None
            else get_runtime_file("logs", "crash_reports")
        )
        self.diagnostics_root = (
            Path(diagnostics_root)
            if diagnostics_root is not None
            else get_runtime_file("logs", "diagnostics")
        )
        self.log_cleanup_enabled = _env_enabled(
            "SCREPH_DPC_ROTATED_LOG_CLEANUP_ENABLED",
            default=True,
        )
        self.crash_cleanup_enabled = _env_enabled(
            "SCREPH_DPC_CRASH_REPORT_CLEANUP_ENABLED",
            default=True,
        )
        self.cleanup_enabled = self.crash_cleanup_enabled
        self._descriptors = (
            DataSurfaceDescriptor(
                area_id=self.logs_area_id,
                title="Current and rotated logs",
                owner_id=self.provider_id,
                data_class=DataClass.DIAGNOSTICS,
                scope=DataScope.GLOBAL,
                cleanup_capability=(
                    CleanupCapability.MANUAL_CLEANUP
                    if self.log_cleanup_enabled
                    else CleanupCapability.INVENTORY_ONLY
                ),
                enforcement_source=EnforcementSource.OWNER_MANAGED,
                coverage_key="diagnostics.logs.global",
                sensitivity="sensitive",
            ),
            DataSurfaceDescriptor(
                area_id=self.crash_area_id,
                title="Crash reports",
                owner_id=self.provider_id,
                data_class=DataClass.DIAGNOSTICS,
                scope=DataScope.GLOBAL,
                cleanup_capability=(
                    CleanupCapability.MANUAL_CLEANUP
                    if self.crash_cleanup_enabled
                    else CleanupCapability.INVENTORY_ONLY
                ),
                enforcement_source=EnforcementSource.OWNER_MANAGED,
                coverage_key="diagnostics.crash_reports.global",
                sensitivity="sensitive",
            ),
            DataSurfaceDescriptor(
                area_id=self.exports_area_id,
                title="Diagnostics exports",
                owner_id=self.provider_id,
                data_class=DataClass.USER_EXPORT,
                scope=DataScope.GLOBAL,
                cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                enforcement_source=EnforcementSource.ADVISORY_ONLY,
                coverage_key="diagnostics.exports.global",
                sensitivity="sensitive",
                authoritative=True,
            ),
        )
        self._inventory_provider = FilesystemInventoryProvider(
            self.provider_id,
            (
                FilesystemSurface(
                    descriptor=self._descriptors[0],
                    root_resolvers=(lambda: self.logs_root,),
                    excluded_root_resolvers=(
                        lambda: self.crash_root,
                        lambda: self.diagnostics_root,
                    ),
                ),
                FilesystemSurface(
                    descriptor=self._descriptors[1],
                    root_resolvers=(lambda: self.crash_root,),
                ),
                FilesystemSurface(
                    descriptor=self._descriptors[2],
                    root_resolvers=(lambda: self.diagnostics_root,),
                ),
            ),
        )
        self._owner_plans: CleanupPlanClaims[
            CrashReportRetentionPlan | LogRetentionPlan
        ] = CleanupPlanClaims()

    def descriptors(self) -> tuple[DataSurfaceDescriptor, ...]:
        return self._descriptors

    def inventory(
        self,
        request: InventoryRequest,
    ) -> tuple[InventorySnapshot, ...]:
        return tuple(self._inventory_provider.inventory(request))

    def preview_cleanup(
        self,
        area_id: str,
        policy: RetentionPolicy,
    ) -> CleanupPlan:
        normalized_area_id = str(area_id or "").strip()
        if normalized_area_id not in {
            self.logs_area_id,
            self.crash_area_id,
        }:
            raise ValueError(
                "Only rotated logs and crash reports support "
                "diagnostics cleanup."
            )
        if (
            normalized_area_id == self.logs_area_id
            and not self.log_cleanup_enabled
        ):
            raise ValueError("Rotated-log cleanup is disabled.")
        if (
            normalized_area_id == self.crash_area_id
            and not self.crash_cleanup_enabled
        ):
            raise ValueError("Crash-report cleanup is disabled.")
        if policy.area_id != normalized_area_id:
            raise ValueError("Retention policy belongs to another data area.")
        if policy.action is not CleanupAction.DELETE:
            raise ValueError("Diagnostics stores support manual delete only.")

        if normalized_area_id == self.logs_area_id:
            owner_plan = preview_rotated_log_prune(
                self.logs_root,
                max_age_days=policy.max_age_days,
                max_files=policy.max_items,
                minimum_retained=max(
                    1,
                    int(policy.minimum_retained_items),
                ),
                grace_period_hours=policy.grace_period_hours,
            )
        else:
            owner_plan = preview_crash_report_prune(
                self.crash_root,
                max_age_days=policy.max_age_days,
                max_reports=policy.max_items,
                minimum_retained=max(
                    1,
                    int(policy.minimum_retained_items),
                ),
                grace_period_hours=policy.grace_period_hours,
            )
        warnings = list(
            dict.fromkeys(
                (
                    *(
                        reason
                        for reason, _report_ids in owner_plan.protected
                    ),
                    *(issue.code for issue in owner_plan.issues),
                )
            )
        )
        if policy.max_bytes is not None:
            warnings.append("max_bytes_not_supported")
        plan = CleanupPlan(
            plan_id=owner_plan.plan_id,
            provider_id=self.provider_id,
            area_id=normalized_area_id,
            policy_id=policy.policy_id,
            policy_revision=policy.revision,
            inventory_generation=owner_plan.generation,
            digest=owner_plan.digest,
            expires_at=_timestamp_iso(owner_plan.expires_at),
            candidate_count=owner_plan.candidate_count,
            candidate_bytes=owner_plan.candidate_bytes,
            protected_count=owner_plan.protected_count,
            warnings=tuple(dict.fromkeys(warnings)),
        )
        self._owner_plans.remember(plan, owner_plan)
        return plan

    def execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        if plan.provider_id != self.provider_id or plan.area_id not in {
            self.logs_area_id,
            self.crash_area_id,
        }:
            raise ValueError("Cleanup plan belongs to another provider.")
        if (
            plan.area_id == self.logs_area_id
            and not self.log_cleanup_enabled
        ):
            raise ValueError("Rotated-log cleanup is disabled.")
        if (
            plan.area_id == self.crash_area_id
            and not self.crash_cleanup_enabled
        ):
            raise ValueError("Crash-report cleanup is disabled.")
        owner_plan = self._owner_plans.claim(plan)

        if plan.area_id == self.logs_area_id:
            if not isinstance(owner_plan, LogRetentionPlan):
                raise ValueError("Cleanup plan has the wrong owner type.")
            owner_receipt = execute_rotated_log_prune(
                owner_plan,
                self.logs_root,
            )
            removed_names = owner_receipt.removed_file_names
            quarantined_names = owner_receipt.quarantined_file_names
            failed_names = owner_receipt.failed_file_names
            receipt_prefix = "rotated_log_receipt"
        else:
            if not isinstance(owner_plan, CrashReportRetentionPlan):
                raise ValueError("Cleanup plan has the wrong owner type.")
            owner_receipt = execute_crash_report_prune(
                owner_plan,
                self.crash_root,
            )
            removed_names = owner_receipt.removed_report_ids
            quarantined_names = owner_receipt.quarantined_report_ids
            failed_names = owner_receipt.failed_report_ids
            receipt_prefix = "crash_report_receipt"
        reason_codes = tuple(
            dict.fromkeys(
                (
                    *(
                        reason
                        for reason, _report_ids in owner_plan.protected
                    ),
                    *(issue.code for issue in owner_plan.issues),
                    *(issue.code for issue in owner_receipt.issues),
                )
            )
        )
        return CleanupReceipt(
            receipt_id=f"{receipt_prefix}_{uuid4().hex}",
            plan_id=plan.plan_id,
            provider_id=self.provider_id,
            area_id=plan.area_id,
            started_at=_timestamp_iso(owner_receipt.started_at),
            completed_at=_timestamp_iso(owner_receipt.completed_at),
            removed_count=len(removed_names),
            removed_bytes=owner_receipt.removed_bytes,
            quarantined_count=len(
                quarantined_names
            ),
            skipped_count=owner_plan.protected_count,
            failed_count=len(failed_names),
            reason_codes=reason_codes,
        )


def build_diagnostics_data_provider() -> DiagnosticsDataProvider:
    return DiagnosticsDataProvider()


def _timestamp_iso(value: float) -> str:
    return datetime.fromtimestamp(
        float(value),
        tz=timezone.utc,
    ).isoformat()


def _env_enabled(name: str, *, default: bool) -> bool:
    fallback = "1" if default else "0"
    return str(os.environ.get(name, fallback) or fallback).strip().lower() not in {
        "0",
        "false",
        "off",
        "no",
    }


__all__ = ["DiagnosticsDataProvider", "build_diagnostics_data_provider"]
