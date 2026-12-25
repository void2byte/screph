"""Application service for bounded inventory across registered owners."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import dataclass, replace
import logging
from threading import RLock

from .contracts import (
    CleanupCapability,
    CleanupPlan,
    CleanupReceipt,
    InventoryRequest,
    InventorySnapshot,
    InventoryStatus,
    RetentionPolicy,
    utc_now_iso,
)
from .cleanup_plans import CleanupPlanClaims
from .policy_store import RetentionPolicyStore
from .receipt_store import CleanupReceiptStore
from .registry import DataProviderRegistry


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _PreviewPolicyState:
    policy: RetentionPolicy | None
    epoch: int


@dataclass(frozen=True, slots=True)
class InventorySummary:
    snapshots: tuple[InventorySnapshot, ...]
    total_files: int
    total_directories: int
    total_bytes: int
    incomplete_area_ids: tuple[str, ...]
    error_area_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "total_files": self.total_files,
            "total_directories": self.total_directories,
            "total_bytes": self.total_bytes,
            "incomplete_area_ids": list(self.incomplete_area_ids),
            "error_area_ids": list(self.error_area_ids),
            "snapshots": [item.to_dict() for item in self.snapshots],
        }


class DataPrivacyService:
    def __init__(
        self,
        registry: DataProviderRegistry,
        *,
        policy_store: RetentionPolicyStore | None = None,
        receipt_store: CleanupReceiptStore | None = None,
    ) -> None:
        registry.validate()
        self.registry = registry
        self.policy_store = policy_store
        self.receipt_store = receipt_store
        self._policy_lock = RLock()
        self._area_locks = {}
        self._policy_epochs: dict[str, int] = {}
        self._cleanup_plans: CleanupPlanClaims[_PreviewPolicyState] = CleanupPlanClaims()
        loaded = (
            policy_store.load()
            if policy_store is not None
            else None
        )
        self._policies_by_area = {
            policy.area_id: policy
            for policy in (loaded.policies if loaded is not None else ())
        }
        self.policy_warnings = (
            loaded.warnings if loaded is not None else ()
        )

    def inventory(
        self,
        *,
        max_workers: int = 4,
        max_entries_per_provider: int = 100_000,
        max_seconds_per_provider: float = 5.0,
        is_cancelled=lambda: False,
    ) -> InventorySummary:
        providers = self.registry.providers()
        if not providers:
            return InventorySummary((), 0, 0, 0, (), ())
        workers = max(1, min(int(max_workers), len(providers)))
        snapshots: list[InventorySnapshot] = []
        with ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="screph-data-inventory",
        ) as executor:
            future_to_provider = {}
            for provider in providers:
                if is_cancelled():
                    snapshots.extend(
                        InventorySnapshot(
                            area_id=area_id,
                            provider_id=provider.provider_id,
                            status=InventoryStatus.CANCELLED,
                            captured_at=utc_now_iso(),
                            incomplete_reasons=("inventory_cancelled",),
                        )
                        for area_id in self.registry.area_ids_for_provider(provider.provider_id)
                    )
                    continue
                future = executor.submit(
                    provider.inventory,
                    InventoryRequest(
                        max_entries=max_entries_per_provider,
                        max_seconds=max_seconds_per_provider,
                        is_cancelled=is_cancelled,
                    ),
                )
                future_to_provider[future] = provider
            for future in as_completed(future_to_provider):
                provider = future_to_provider[future]
                try:
                    supplied = tuple(future.result())
                    snapshots.extend(
                        self._normalize_provider_snapshots(provider.provider_id, supplied)
                    )
                except Exception as exc:
                    snapshots.extend(
                        InventorySnapshot.error(
                            area_id,
                            provider.provider_id,
                            reason=f"provider_error:{type(exc).__name__}",
                        )
                        for area_id in self.registry.area_ids_for_provider(
                            provider.provider_id
                        )
                    )
        ordered = tuple(sorted(snapshots, key=lambda item: item.area_id))
        return InventorySummary(
            snapshots=ordered,
            total_files=sum(item.file_count for item in ordered),
            total_directories=sum(item.directory_count for item in ordered),
            total_bytes=sum(item.byte_count for item in ordered),
            incomplete_area_ids=tuple(
                item.area_id
                for item in ordered
                if item.status in {
                    InventoryStatus.INCOMPLETE,
                    InventoryStatus.CANCELLED,
                }
            ),
            error_area_ids=tuple(
                item.area_id
                for item in ordered
                if item.status is InventoryStatus.ERROR
            ),
        )

    def preview_cleanup(
        self,
        area_id: str,
        policy: RetentionPolicy,
    ) -> CleanupPlan:
        normalized_area_id = str(area_id or "").strip()
        with self._area_lock(normalized_area_id):
            return self._preview_cleanup(normalized_area_id, policy)

    def _area_lock(self, area_id: str):
        # Always acquire an area's lock before the policy aggregate lock.
        with self._policy_lock:
            return self._area_locks.setdefault(area_id, RLock())

    def _preview_policy_state(self, area_id: str) -> _PreviewPolicyState:
        with self._policy_lock:
            return _PreviewPolicyState(
                policy=deepcopy(self._policies_by_area.get(area_id)),
                epoch=self._policy_epochs.get(area_id, 0),
            )

    def _preview_cleanup(self, normalized_area_id: str, policy: RetentionPolicy) -> CleanupPlan:
        descriptor = self.registry.descriptor(normalized_area_id)
        if descriptor is None:
            raise KeyError(f"Unknown data area: {normalized_area_id}.")
        if policy.area_id != normalized_area_id:
            raise ValueError("Retention policy belongs to another data area.")
        if descriptor.cleanup_capability not in {
            CleanupCapability.PREVIEW,
            CleanupCapability.MANUAL_CLEANUP,
            CleanupCapability.SCHEDULED_CLEANUP,
        }:
            raise ValueError(
                f"Data area {normalized_area_id!r} does not support cleanup."
            )
        provider = self.registry.cleanup_provider(normalized_area_id)
        if provider is None:
            raise ValueError(
                f"Data area {normalized_area_id!r} has no owner cleanup API."
            )
        plan = provider.preview_cleanup(normalized_area_id, policy)
        if (
            plan.area_id != normalized_area_id
            or plan.provider_id != descriptor.owner_id
            or plan.policy_id != policy.policy_id
            or plan.policy_revision != policy.revision
        ):
            raise ValueError("Cleanup provider returned a foreign plan.")
        self._cleanup_plans.remember(
            plan, self._preview_policy_state(normalized_area_id)
        )
        return plan

    def execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        with self._area_lock(plan.area_id):
            return self._execute_cleanup(plan)

    def _execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        descriptor = self.registry.descriptor(plan.area_id)
        if descriptor is None:
            raise KeyError(f"Unknown data area: {plan.area_id}.")
        if descriptor.owner_id != plan.provider_id:
            raise ValueError("Cleanup plan owner does not match data area.")
        if descriptor.cleanup_capability not in {
            CleanupCapability.MANUAL_CLEANUP,
            CleanupCapability.SCHEDULED_CLEANUP,
        }:
            raise ValueError(f"Data area {plan.area_id!r} does not support cleanup execution.")
        provider = self.registry.cleanup_provider(plan.area_id)
        if provider is None:
            raise ValueError(
                f"Data area {plan.area_id!r} has no owner cleanup API."
            )
        saved_policy = self._cleanup_plans.claim(plan)
        if saved_policy != self._preview_policy_state(plan.area_id):
            raise ValueError("Retention policy changed after cleanup preview.")
        receipt = provider.execute_cleanup(plan)
        if (
            receipt.plan_id != plan.plan_id
            or receipt.area_id != plan.area_id
            or receipt.provider_id != plan.provider_id
        ):
            raise ValueError("Cleanup provider returned a foreign receipt.")
        if self.receipt_store is not None:
            try:
                self.receipt_store.append(receipt)
            except Exception:
                logger.exception(
                    "data_privacy.cleanup_receipt_write_failed area_id=%s "
                    "receipt_id=%s",
                    receipt.area_id,
                    receipt.receipt_id,
                )
                receipt = replace(
                    receipt,
                    reason_codes=tuple(
                        dict.fromkeys(
                            (
                                *receipt.reason_codes,
                                "receipt_persist_failed",
                            )
                        )
                    ),
                )
        return receipt

    def policies(self) -> tuple[RetentionPolicy, ...]:
        with self._policy_lock:
            return tuple(
                self._policies_by_area[key]
                for key in sorted(self._policies_by_area)
            )

    def policy_for_area(self, area_id: str) -> RetentionPolicy | None:
        with self._policy_lock:
            return self._policies_by_area.get(str(area_id or "").strip())

    def save_policy(self, policy: RetentionPolicy) -> RetentionPolicy:
        if self.policy_store is None:
            raise RuntimeError("Retention policy store is not configured.")
        descriptor = self.registry.descriptor(policy.area_id)
        if descriptor is None:
            raise KeyError(f"Unknown data area: {policy.area_id}.")
        with self._area_lock(policy.area_id), self._policy_lock:
            existing = self._policies_by_area.get(policy.area_id)
            if existing is not None and policy.revision <= existing.revision:
                raise ValueError(
                    "Retention policy revision must increase."
                )
            updated = dict(self._policies_by_area)
            updated[policy.area_id] = policy
            self.policy_store.save(tuple(updated.values()))
            self._policies_by_area = updated
            self._policy_epochs[policy.area_id] = self._policy_epochs.get(policy.area_id, 0) + 1
        return policy

    def remove_policy(self, area_id: str) -> bool:
        if self.policy_store is None:
            raise RuntimeError("Retention policy store is not configured.")
        normalized = str(area_id or "").strip()
        with self._area_lock(normalized), self._policy_lock:
            if normalized not in self._policies_by_area:
                return False
            updated = dict(self._policies_by_area)
            updated.pop(normalized, None)
            self.policy_store.save(tuple(updated.values()))
            self._policies_by_area = updated
            self._policy_epochs[normalized] = self._policy_epochs.get(normalized, 0) + 1
        return True

    def _normalize_provider_snapshots(
        self,
        provider_id: str,
        supplied: tuple[InventorySnapshot, ...],
    ) -> tuple[InventorySnapshot, ...]:
        expected = self.registry.area_ids_for_provider(provider_id)
        by_id: dict[str, InventorySnapshot] = {}
        for snapshot in supplied:
            if snapshot.provider_id != provider_id:
                raise ValueError(
                    f"Provider {provider_id!r} returned foreign snapshot."
                )
            if snapshot.area_id not in expected:
                raise ValueError(
                    f"Provider {provider_id!r} returned unknown area "
                    f"{snapshot.area_id!r}."
                )
            if snapshot.area_id in by_id:
                raise ValueError(
                    f"Provider {provider_id!r} returned duplicate area "
                    f"{snapshot.area_id!r}."
                )
            by_id[snapshot.area_id] = snapshot
        return tuple(
            by_id.get(area_id)
            or InventorySnapshot.error(
                area_id,
                provider_id,
                reason="provider_snapshot_missing",
            )
            for area_id in expected
        )
