"""CV result inventory with owner-backed static-session cleanup."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import uuid4

from screen_selector.cv.result_store.retention import (
    CVResultRetentionPlan,
    execute_cv_result_prune,
    preview_cv_result_prune,
)
from screen_selector.cv.result_store.temporal_retention import (
    TemporalRunRetentionPlan,
    execute_temporal_run_prune,
    preview_temporal_run_prune,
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


class CVResultsDataProvider:
    provider_id = "cv_results_data"
    image_area_id = "cv.results.image.global"
    temporal_area_id = "cv.results.temporal.global"

    def __init__(
        self,
        *,
        results_root: str | Path | None = None,
        temporal_root: str | Path | None = None,
    ) -> None:
        self.results_root = (
            Path(results_root)
            if results_root is not None
            else get_runtime_file("screen_selector", "cv", "results")
        )
        self.temporal_root = (
            Path(temporal_root)
            if temporal_root is not None
            else self.results_root / "temporal"
        )
        self.cleanup_enabled = _env_enabled(
            "SCREPH_DPC_CV_RESULT_CLEANUP_ENABLED",
            default=True,
        )
        self.temporal_cleanup_enabled = _env_enabled(
            "SCREPH_DPC_TEMPORAL_CV_CLEANUP_ENABLED",
            default=True,
        )
        self._descriptors = (
            DataSurfaceDescriptor(
                area_id=self.image_area_id,
                title="Static CV runtime results",
                owner_id=self.provider_id,
                data_class=DataClass.DERIVED_RESULT,
                scope=DataScope.GLOBAL,
                cleanup_capability=(
                    CleanupCapability.MANUAL_CLEANUP
                    if self.cleanup_enabled
                    else CleanupCapability.INVENTORY_ONLY
                ),
                enforcement_source=EnforcementSource.OWNER_MANAGED,
                coverage_key="cv.results.image.global",
                sensitivity="sensitive",
                rebuildable=False,
            ),
            DataSurfaceDescriptor(
                area_id=self.temporal_area_id,
                title="Temporal CV runtime results",
                owner_id=self.provider_id,
                data_class=DataClass.DERIVED_RESULT,
                scope=DataScope.GLOBAL,
                cleanup_capability=(
                    CleanupCapability.MANUAL_CLEANUP
                    if self.temporal_cleanup_enabled
                    else CleanupCapability.INVENTORY_ONLY
                ),
                enforcement_source=EnforcementSource.OWNER_MANAGED,
                coverage_key="cv.results.temporal.global",
                sensitivity="sensitive",
                rebuildable=False,
            ),
        )
        self._inventory_provider = FilesystemInventoryProvider(
            self.provider_id,
            (
                FilesystemSurface(
                    descriptor=self._descriptors[0],
                    root_resolvers=(lambda: self.results_root,),
                    excluded_root_resolvers=(lambda: self.temporal_root,),
                ),
                FilesystemSurface(
                    descriptor=self._descriptors[1],
                    root_resolvers=(lambda: self.temporal_root,),
                ),
            ),
        )
        self._owner_plans: CleanupPlanClaims[
            CVResultRetentionPlan | TemporalRunRetentionPlan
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
        if policy.area_id != normalized_area_id:
            raise ValueError("Retention policy belongs to another data area.")
        if policy.action is not CleanupAction.DELETE:
            raise ValueError("CV results support manual delete only.")

        if normalized_area_id == self.image_area_id:
            if not self.cleanup_enabled:
                raise ValueError("Static CV result cleanup is disabled.")
            owner_plan = preview_cv_result_prune(
                self.results_root,
                max_age_days=policy.max_age_days,
                max_sessions=policy.max_items,
                minimum_retained=max(
                    1,
                    int(policy.minimum_retained_items),
                ),
                grace_period_hours=policy.grace_period_hours,
            )
        elif normalized_area_id == self.temporal_area_id:
            if not self.temporal_cleanup_enabled:
                raise ValueError("Temporal CV result cleanup is disabled.")
            owner_plan = preview_temporal_run_prune(
                self.temporal_root,
                max_age_days=policy.max_age_days,
                max_runs=policy.max_items,
                minimum_retained=max(
                    1,
                    int(policy.minimum_retained_items),
                ),
                grace_period_hours=policy.grace_period_hours,
            )
        else:
            raise KeyError(f"Unknown CV results data area: {area_id}.")
        warnings = list(
            dict.fromkeys(
                (
                    *(
                        reason
                        for reason, _session_ids in owner_plan.protected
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
            self.image_area_id,
            self.temporal_area_id,
        }:
            raise ValueError("Cleanup plan belongs to another provider.")
        if plan.area_id == self.image_area_id and not self.cleanup_enabled:
            raise ValueError("Static CV result cleanup is disabled.")
        if (
            plan.area_id == self.temporal_area_id
            and not self.temporal_cleanup_enabled
        ):
            raise ValueError("Temporal CV result cleanup is disabled.")
        owner_plan = self._owner_plans.claim(plan)

        if plan.area_id == self.image_area_id:
            if not isinstance(owner_plan, CVResultRetentionPlan):
                raise ValueError("Cleanup plan has the wrong CV owner type.")
            owner_receipt = execute_cv_result_prune(
                owner_plan,
                self.results_root,
            )
            receipt_prefix = "cv_result_receipt"
            removed_count = len(owner_receipt.removed_session_ids)
            quarantined_count = len(
                owner_receipt.quarantined_session_ids
            )
            failed_count = len(owner_receipt.failed_session_ids)
        else:
            if not isinstance(owner_plan, TemporalRunRetentionPlan):
                raise ValueError(
                    "Cleanup plan has the wrong temporal owner type."
                )
            owner_receipt = execute_temporal_run_prune(
                owner_plan,
                self.temporal_root,
            )
            receipt_prefix = "temporal_run_receipt"
            removed_count = len(owner_receipt.removed_run_ids)
            quarantined_count = len(
                owner_receipt.quarantined_run_ids
            )
            failed_count = len(owner_receipt.failed_run_ids)
        reason_codes = tuple(
            dict.fromkeys(
                (
                    *(
                        reason
                        for reason, _session_ids in owner_plan.protected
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
            removed_count=removed_count,
            removed_bytes=owner_receipt.removed_bytes,
            quarantined_count=quarantined_count,
            skipped_count=owner_plan.protected_count,
            failed_count=failed_count,
            reason_codes=reason_codes,
        )


def build_cv_results_data_provider() -> CVResultsDataProvider:
    return CVResultsDataProvider()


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


__all__ = ["CVResultsDataProvider", "build_cv_results_data_provider"]
