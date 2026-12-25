"""Capture autosave inventory and owner-backed manual cleanup."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import uuid4

from screen_selector.capture.retention import (
    CaptureAutosaveRetentionPlan,
    execute_capture_autosave_prune,
    preview_capture_autosave_prune,
)
from utils.app_paths import get_runtime_file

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


class CaptureDataProvider:
    provider_id = "capture_data"
    area_id = "capture.autosave.global"

    def __init__(
        self,
        *,
        autosave_root: str | Path | None = None,
    ) -> None:
        self.autosave_root = (
            Path(autosave_root)
            if autosave_root is not None
            else get_runtime_file(
                "screen_selector",
                "capture",
                "autosave",
            )
        )
        self.cleanup_enabled = _env_enabled(
            "SCREPH_DPC_CAPTURE_AUTOSAVE_CLEANUP_ENABLED",
            default=True,
        )
        self._descriptor = DataSurfaceDescriptor(
            area_id=self.area_id,
            title="Capture autosaves",
            owner_id=self.provider_id,
            data_class=DataClass.DERIVED_RESULT,
            scope=DataScope.GLOBAL,
            cleanup_capability=(
                CleanupCapability.MANUAL_CLEANUP
                if self.cleanup_enabled
                else CleanupCapability.INVENTORY_ONLY
            ),
            enforcement_source=EnforcementSource.OWNER_MANAGED,
            coverage_key="capture.autosave.global",
            sensitivity="sensitive",
        )
        self._inventory_provider = FilesystemInventoryProvider(
            self.provider_id,
            (
                FilesystemSurface(
                    descriptor=self._descriptor,
                    root_resolvers=(lambda: self.autosave_root,),
                ),
            ),
        )
        self._owner_plans: CleanupPlanClaims[
            CaptureAutosaveRetentionPlan
        ] = CleanupPlanClaims()

    def descriptors(self) -> tuple[DataSurfaceDescriptor, ...]:
        return (self._descriptor,)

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
        if not self.cleanup_enabled:
            raise ValueError("Capture autosave cleanup is disabled.")
        if str(area_id or "").strip() != self.area_id:
            raise KeyError(f"Unknown Capture data area: {area_id}.")
        if policy.area_id != self.area_id:
            raise ValueError("Retention policy belongs to another data area.")
        if policy.action is not CleanupAction.DELETE:
            raise ValueError("Capture autosaves support manual delete only.")

        owner_plan = preview_capture_autosave_prune(
            self.autosave_root,
            max_age_days=policy.max_age_days,
            max_autosaves=policy.max_items,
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
                        for reason, _autosave_ids in owner_plan.protected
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
            area_id=self.area_id,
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
        if not self.cleanup_enabled:
            raise ValueError("Capture autosave cleanup is disabled.")
        if plan.provider_id != self.provider_id or plan.area_id != self.area_id:
            raise ValueError("Cleanup plan belongs to another provider.")
        owner_plan = self._owner_plans.claim(plan)

        owner_receipt = execute_capture_autosave_prune(
            owner_plan,
            self.autosave_root,
        )
        reason_codes = tuple(
            dict.fromkeys(
                (
                    *(
                        reason
                        for reason, _autosave_ids in owner_plan.protected
                    ),
                    *(issue.code for issue in owner_plan.issues),
                    *(issue.code for issue in owner_receipt.issues),
                )
            )
        )
        return CleanupReceipt(
            receipt_id=f"capture_autosave_receipt_{uuid4().hex}",
            plan_id=plan.plan_id,
            provider_id=self.provider_id,
            area_id=self.area_id,
            started_at=_timestamp_iso(owner_receipt.started_at),
            completed_at=_timestamp_iso(owner_receipt.completed_at),
            removed_count=len(owner_receipt.removed_autosave_ids),
            removed_bytes=owner_receipt.removed_bytes,
            quarantined_count=len(
                owner_receipt.quarantined_autosave_ids
            ),
            skipped_count=owner_plan.protected_count,
            failed_count=len(owner_receipt.failed_autosave_ids),
            reason_codes=reason_codes,
        )


def build_capture_data_provider() -> CaptureDataProvider:
    return CaptureDataProvider()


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


__all__ = ["CaptureDataProvider", "build_capture_data_provider"]
