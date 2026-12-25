"""LLM usage inventory and owner-backed atomic cleanup adapter."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from uuid import uuid4

from llm.core.usage import LLMUsagePrunePlan, LLMUsageStore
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


class LLMUsageDataProvider:
    provider_id = "llm_usage_data"
    area_id = "llm.usage.global"

    def __init__(self, usage_store: LLMUsageStore | None = None) -> None:
        self.usage_store = usage_store or LLMUsageStore()
        self.cleanup_enabled = _env_enabled(
            "SCREPH_DPC_LLM_USAGE_CLEANUP_ENABLED",
            default=True,
        )
        self._descriptor = DataSurfaceDescriptor(
            area_id=self.area_id,
            title="LLM usage events",
            owner_id=self.provider_id,
            data_class=DataClass.USAGE_METADATA,
            scope=DataScope.GLOBAL,
            cleanup_capability=(
                CleanupCapability.MANUAL_CLEANUP
                if self.cleanup_enabled
                else CleanupCapability.INVENTORY_ONLY
            ),
            enforcement_source=(
                EnforcementSource.CENTER_OVERRIDE
                if self.cleanup_enabled
                else EnforcementSource.ADVISORY_ONLY
            ),
            coverage_key="llm.usage.global",
            sensitivity="internal",
            rebuildable=True,
        )
        self._inventory_provider = FilesystemInventoryProvider(
            self.provider_id,
            (
                FilesystemSurface(
                    descriptor=self._descriptor,
                    root_resolvers=(lambda: self.usage_store.path,),
                ),
            ),
        )
        self._owner_plans: CleanupPlanClaims[
            LLMUsagePrunePlan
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
            raise ValueError("LLM usage cleanup is disabled.")
        if str(area_id or "").strip() != self.area_id:
            raise KeyError(f"Unknown LLM usage data area: {area_id}.")
        if policy.area_id != self.area_id:
            raise ValueError("Retention policy belongs to another data area.")
        if policy.action is not CleanupAction.DELETE:
            raise ValueError("LLM usage supports manual delete only.")
        owner_plan = self.usage_store.preview_prune(
            max_age_days=policy.max_age_days,
            max_events=policy.max_items,
            minimum_retained=policy.minimum_retained_items,
        )
        warnings: list[str] = []
        if policy.max_bytes is not None:
            warnings.append("max_bytes_not_supported")
        if owner_plan.protected_invalid_count:
            warnings.append("invalid_rows_protected")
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
            protected_count=owner_plan.protected_invalid_count,
            warnings=tuple(warnings),
        )
        self._owner_plans.remember(plan, owner_plan)
        return plan

    def execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        if not self.cleanup_enabled:
            raise ValueError("LLM usage cleanup is disabled.")
        if plan.provider_id != self.provider_id or plan.area_id != self.area_id:
            raise ValueError("Cleanup plan belongs to another provider.")
        owner_plan = self._owner_plans.claim(plan)
        owner_receipt = self.usage_store.execute_prune(owner_plan)
        reason_codes = (
            ("invalid_rows_protected",)
            if owner_receipt.protected_invalid_count
            else ()
        )
        return CleanupReceipt(
            receipt_id=f"llm_usage_receipt_{uuid4().hex}",
            plan_id=plan.plan_id,
            provider_id=self.provider_id,
            area_id=self.area_id,
            started_at=_timestamp_iso(owner_receipt.started_at),
            completed_at=_timestamp_iso(owner_receipt.completed_at),
            removed_count=owner_receipt.removed_count,
            removed_bytes=owner_receipt.removed_bytes,
            skipped_count=owner_receipt.protected_invalid_count,
            reason_codes=reason_codes,
        )


def build_llm_usage_data_provider() -> LLMUsageDataProvider:
    return LLMUsageDataProvider(
        LLMUsageStore(get_runtime_file("llm", "usage_events.jsonl"))
    )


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
