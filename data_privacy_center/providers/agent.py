"""Assistant inventory and generation-bound session cleanup adapter."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import uuid4

from ai_agent.chat.session_retention import (
    AgentSessionRetentionPlan,
    execute_agent_session_prune,
    preview_agent_session_prune,
)
from ai_agent.chat.session_storage import dialogue_storage
from ai_agent.history_retention import (
    AgentHistoryRetentionPlan,
    execute_agent_history_prune,
    preview_agent_history_prune,
)
from screph_storage.trash import trash_root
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


class AgentDataProvider:
    provider_id = "agent_data"
    sessions_area_id = "agent.sessions.global"
    history_area_id = "agent.history.global"

    def __init__(
        self,
        *,
        sessions_root: str | Path | None = None,
        history_path: str | Path | None = None,
    ) -> None:
        self.cleanup_enabled = _env_enabled(
            "SCREPH_DPC_AGENT_SESSION_CLEANUP_ENABLED",
            default=True,
        )
        self.history_cleanup_enabled = _env_enabled(
            "SCREPH_DPC_AGENT_HISTORY_CLEANUP_ENABLED",
            default=True,
        )
        self.sessions_root = (
            Path(sessions_root)
            if sessions_root is not None
            else get_runtime_file(
                "runtime",
                "ai_assistant",
                "sessions",
            )
        )
        self.history_path = (
            Path(history_path)
            if history_path is not None
            else get_runtime_file(
                "runtime",
                "ai_assistant",
                "history.jsonl",
            )
        )
        self._descriptors = (
            DataSurfaceDescriptor(
                area_id=self.sessions_area_id,
                title="Assistant sessions and attachments",
                owner_id=self.provider_id,
                data_class=DataClass.AGENT_HISTORY,
                scope=DataScope.GLOBAL,
                cleanup_capability=(
                    CleanupCapability.MANUAL_CLEANUP
                    if self.cleanup_enabled
                    else CleanupCapability.INVENTORY_ONLY
                ),
                enforcement_source=(
                    EnforcementSource.CENTER_OVERRIDE
                    if self.cleanup_enabled
                    else EnforcementSource.OWNER_MANAGED
                ),
                coverage_key="agent.sessions.global",
                sensitivity="sensitive",
            ),
            DataSurfaceDescriptor(
                area_id=self.history_area_id,
                title="Assistant action history",
                owner_id=self.provider_id,
                data_class=DataClass.AGENT_HISTORY,
                scope=DataScope.GLOBAL,
                cleanup_capability=(
                    CleanupCapability.MANUAL_CLEANUP
                    if self.history_cleanup_enabled
                    else CleanupCapability.INVENTORY_ONLY
                ),
                enforcement_source=EnforcementSource.OWNER_MANAGED,
                coverage_key="agent.history.global",
                sensitivity="sensitive",
            ),
        )
        self._inventory_provider = FilesystemInventoryProvider(
            self.provider_id,
            (
                FilesystemSurface(
                    descriptor=self._descriptors[0],
                    root_resolvers=(lambda: self.sessions_root,),
                    # Counted, and emptied, with the trash of the other projects (project_storage).
                    excluded_root_resolvers=(lambda: trash_root(dialogue_storage(self.sessions_root)),),
                ),
                FilesystemSurface(
                    descriptor=self._descriptors[1],
                    root_resolvers=(lambda: self.history_path,),
                ),
            ),
        )
        self._owner_plans: CleanupPlanClaims[
            AgentSessionRetentionPlan | AgentHistoryRetentionPlan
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
            raise ValueError("Assistant history supports manual delete only.")
        if normalized_area_id == self.sessions_area_id:
            if not self.cleanup_enabled:
                raise ValueError("Agent session cleanup is disabled.")
            owner_plan = preview_agent_session_prune(
                self.sessions_root,
                max_age_days=policy.max_age_days,
                max_sessions=policy.max_items,
                minimum_retained=max(
                    1,
                    int(policy.minimum_retained_items),
                ),
                grace_period_hours=policy.grace_period_hours,
            )
            warnings = tuple(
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
            protected_count = owner_plan.protected_count
        elif normalized_area_id == self.history_area_id:
            if not self.history_cleanup_enabled:
                raise ValueError("Assistant history cleanup is disabled.")
            owner_plan = preview_agent_history_prune(
                self.history_path,
                max_age_days=policy.max_age_days,
                max_events=policy.max_items,
                minimum_retained=max(
                    1,
                    int(policy.minimum_retained_items),
                ),
            )
            warnings = (
                ("invalid_rows_protected",)
                if owner_plan.protected_invalid_count
                else ()
            )
            protected_count = owner_plan.protected_invalid_count
        else:
            raise KeyError(f"Unknown Assistant data area: {area_id}.")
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
            protected_count=protected_count,
            warnings=warnings,
        )
        self._owner_plans.remember(plan, owner_plan)
        return plan

    def execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        if plan.provider_id != self.provider_id or plan.area_id not in {
            self.sessions_area_id,
            self.history_area_id,
        }:
            raise ValueError("Cleanup plan belongs to another provider.")
        if plan.area_id == self.sessions_area_id and not self.cleanup_enabled:
            raise ValueError("Agent session cleanup is disabled.")
        if (
            plan.area_id == self.history_area_id
            and not self.history_cleanup_enabled
        ):
            raise ValueError("Assistant history cleanup is disabled.")
        owner_plan = self._owner_plans.claim(plan)
        if plan.area_id == self.sessions_area_id:
            if not isinstance(owner_plan, AgentSessionRetentionPlan):
                raise ValueError(
                    "Cleanup plan has the wrong Assistant owner type."
                )
            owner_receipt = execute_agent_session_prune(
                owner_plan,
                self.sessions_root,
            )
            receipt_prefix = "agent_session_receipt"
            removed_count = len(owner_receipt.removed_session_ids)
            quarantined_count = len(
                owner_receipt.quarantined_session_ids
            )
            failed_count = len(owner_receipt.failed_session_ids)
            skipped_count = owner_plan.protected_count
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
        else:
            if not isinstance(owner_plan, AgentHistoryRetentionPlan):
                raise ValueError(
                    "Cleanup plan has the wrong history owner type."
                )
            owner_receipt = execute_agent_history_prune(
                owner_plan,
                self.history_path,
            )
            receipt_prefix = "agent_history_receipt"
            removed_count = owner_receipt.removed_count
            quarantined_count = 0
            failed_count = 0
            skipped_count = owner_receipt.protected_invalid_count
            reason_codes = (
                ("invalid_rows_protected",)
                if owner_receipt.protected_invalid_count
                else ()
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
            skipped_count=skipped_count,
            failed_count=failed_count,
            reason_codes=reason_codes,
        )


def build_agent_data_provider() -> AgentDataProvider:
    return AgentDataProvider()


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
