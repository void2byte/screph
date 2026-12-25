from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import uuid4

import pytest

from data_privacy_center import cleanup_plans
from data_privacy_center.cleanup_plans import CleanupPlanClaims
from data_privacy_center.contracts import (
    CleanupAction, CleanupCapability, CleanupPlan, CleanupReceipt, DataClass,
    DataScope, DataSurfaceDescriptor, EnforcementSource, InventoryStatus,
    RetentionPolicy, utc_now_iso,
)
from data_privacy_center.policy_store import RetentionPolicyStore
from data_privacy_center.registry import DataProviderRegistry
from data_privacy_center.service import DataPrivacyService


class _Provider:
    provider_id = "test.owner"
    area_id = "test.area"

    def __init__(self, candidate, capability=CleanupCapability.MANUAL_CLEANUP):
        self.candidate = candidate
        self.capability = capability
        self.execute_count = 0
        self.before_preview = lambda: None
        self.before_execute = lambda: None

    def descriptors(self):
        return (DataSurfaceDescriptor(
            area_id=self.area_id, title="Test data", owner_id=self.provider_id,
            data_class=DataClass.CACHE, scope=DataScope.GLOBAL,
            cleanup_capability=self.capability,
            enforcement_source=EnforcementSource.OWNER_MANAGED,
            coverage_key=self.area_id,
        ),)

    def inventory(self, request):
        raise AssertionError("Cancelled providers must not run")

    def preview_cleanup(self, area_id, policy):
        self.before_preview()
        return CleanupPlan(
            plan_id="plan." + uuid4().hex, provider_id=self.provider_id,
            area_id=area_id, policy_id=policy.policy_id,
            policy_revision=policy.revision, inventory_generation="generation.1",
            digest="digest.1", candidate_count=1, candidate_bytes=7,
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        )

    def execute_cleanup(self, plan):
        self.execute_count += 1
        self.before_execute()
        self.candidate.unlink()
        return CleanupReceipt(
            receipt_id="receipt." + uuid4().hex, plan_id=plan.plan_id,
            provider_id=self.provider_id, area_id=self.area_id,
            started_at=utc_now_iso(), completed_at=utc_now_iso(),
            removed_count=1, removed_bytes=7,
        )


def _setup(tmp_path, capability=CleanupCapability.MANUAL_CLEANUP):
    candidate = tmp_path / "candidate.bin"
    candidate.write_bytes(b"private")
    provider = _Provider(candidate, capability)
    registry = DataProviderRegistry()
    registry.register(provider)
    service = DataPrivacyService(
        registry, policy_store=RetentionPolicyStore(tmp_path / "policies.json")
    )
    policy = RetentionPolicy(
        policy_id="policy.test", area_id=provider.area_id,
        action=CleanupAction.DELETE, max_items=0,
    )
    return service, provider, policy


@pytest.mark.parametrize("initially_saved,change", [
    (False, "save"), (True, "save"), (True, "remove"),
])
def test_changed_saved_policy_rejects_existing_draft_plan(tmp_path, initially_saved, change):
    service, provider, saved = _setup(tmp_path)
    if initially_saved:
        service.save_policy(saved)
    draft = replace(saved, policy_id="policy.unsaved", max_age_days=10)
    plan = service.preview_cleanup(provider.area_id, draft)
    if change == "remove":
        service.remove_policy(provider.area_id)
    else:
        service.save_policy(replace(saved, revision=2))
    with pytest.raises(ValueError, match="policy changed"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 0
    assert provider.candidate.read_bytes() == b"private"


@pytest.mark.parametrize("initially_saved", [False, True])
def test_policy_changes_invalidate_plan_even_when_original_state_returns(tmp_path, initially_saved):
    service, provider, policy = _setup(tmp_path)
    if initially_saved:
        service.save_policy(policy)
    original_state = service.policy_for_area(provider.area_id)
    plan = service.preview_cleanup(provider.area_id, policy)
    if initially_saved:
        service.remove_policy(provider.area_id)
        service.save_policy(policy)
    else:
        service.save_policy(policy)
        service.remove_policy(provider.area_id)
    assert service.policy_for_area(provider.area_id) == original_state
    with pytest.raises(ValueError, match="policy changed"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 0
    assert provider.candidate.read_bytes() == b"private"


@pytest.mark.parametrize("initially_saved", [False, True])
def test_unsaved_policy_can_execute_while_saved_policy_is_unchanged(tmp_path, initially_saved):
    service, provider, saved = _setup(tmp_path)
    if initially_saved:
        service.save_policy(saved)
    draft = replace(saved, policy_id="policy.unsaved", max_age_days=10)
    plan = service.preview_cleanup(provider.area_id, draft)
    assert service.execute_cleanup(plan).removed_count == 1
    with pytest.raises(ValueError, match="unknown or no longer available"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 1


def test_service_rejects_preview_only_execution(tmp_path):
    service, provider, policy = _setup(tmp_path, CleanupCapability.PREVIEW)
    plan = service.preview_cleanup(provider.area_id, policy)
    with pytest.raises(ValueError, match="does not support cleanup execution"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 0
    assert provider.candidate.exists()


def test_service_does_not_accept_an_unregistered_owner_plan(tmp_path):
    service, provider, policy = _setup(tmp_path)
    plan = provider.preview_cleanup(provider.area_id, policy)
    with pytest.raises(ValueError, match="unknown or no longer available"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 0
    assert provider.candidate.exists()


@pytest.mark.parametrize("overrides", [
    {"policy_id": "policy.other"}, {"policy_revision": 50},
    {"expires_at": "not-a-timestamp"}, {"protected_count": 50},
    {"warnings": ("different",)}, {"digest": "different"},
])
def test_full_plan_must_match_before_any_owner_effect(tmp_path, overrides):
    service, provider, policy = _setup(tmp_path)
    plan = service.preview_cleanup(provider.area_id, policy)
    with pytest.raises(ValueError, match="does not match owner preview"):
        service.execute_cleanup(replace(plan, **overrides))
    assert provider.execute_count == 0
    assert provider.candidate.read_bytes() == b"private"
    assert service.execute_cleanup(plan).removed_count == 1


def test_expired_plan_never_reaches_owner(tmp_path, monkeypatch):
    service, provider, policy = _setup(tmp_path)
    plan = service.preview_cleanup(provider.area_id, policy)
    later = datetime.fromisoformat(plan.expires_at) + timedelta(seconds=1)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later

    monkeypatch.setattr(cleanup_plans, "datetime", Later)
    with pytest.raises(ValueError, match="expired"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 0
    assert provider.candidate.exists()


def test_owner_failure_after_claim_cannot_be_retried(tmp_path):
    service, provider, policy = _setup(tmp_path)
    plan = service.preview_cleanup(provider.area_id, policy)

    def fail():
        raise OSError("owner failed after claiming")

    provider.before_execute = fail
    with pytest.raises(OSError, match="owner failed"):
        service.execute_cleanup(plan)
    with pytest.raises(ValueError, match="unknown or no longer available"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 1
    assert provider.candidate.exists()


def test_receipt_failure_reports_completed_cleanup_and_disallows_retry(tmp_path):
    service, provider, policy = _setup(tmp_path)

    class BrokenReceiptStore:
        def append(self, receipt):
            raise OSError("receipt storage unavailable")

    service.receipt_store = BrokenReceiptStore()
    plan = service.preview_cleanup(provider.area_id, policy)
    receipt = service.execute_cleanup(plan)
    assert receipt.removed_count == 1
    assert "receipt_persist_failed" in receipt.reason_codes
    assert not provider.candidate.exists()
    with pytest.raises(ValueError, match="unknown or no longer available"):
        service.execute_cleanup(plan)
    assert provider.execute_count == 1


@pytest.mark.parametrize("mutation", ["save", "remove"])
@pytest.mark.parametrize("phase", ["preview", "execute"])
def test_policy_mutation_serializes_with_area_operation(tmp_path, mutation, phase):
    service, provider, policy = _setup(tmp_path)
    service.save_policy(policy)
    plan = service.preview_cleanup(provider.area_id, policy)
    entered, release, changing, changed = (Event() for _ in range(4))

    def block():
        entered.set()
        assert release.wait(5)
        assert service.policy_for_area(provider.area_id) == policy

    setattr(provider, "before_" + phase, block)

    def mutate():
        changing.set()
        if mutation == "save":
            service.save_policy(replace(policy, revision=2))
        else:
            service.remove_policy(provider.area_id)
        changed.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        work = executor.submit(
            service.preview_cleanup, provider.area_id, policy
        ) if phase == "preview" else executor.submit(service.execute_cleanup, plan)
        try:
            assert entered.wait(5)
            writer = executor.submit(mutate)
            assert changing.wait(5)
            assert not changed.wait(0.05)
        finally:
            release.set()
        outcome = work.result(timeout=5)
        writer.result(timeout=5)
    assert changed.is_set()
    if phase == "preview":
        with pytest.raises(ValueError, match="policy changed"):
            service.execute_cleanup(outcome)
        assert provider.candidate.exists()


def test_concurrent_service_execute_calls_owner_once(tmp_path):
    service, provider, policy = _setup(tmp_path)
    plan = service.preview_cleanup(provider.area_id, policy)
    entered, release, second_started = Event(), Event(), Event()

    def block():
        entered.set()
        assert release.wait(5)

    def second():
        second_started.set()
        return service.execute_cleanup(plan)

    provider.before_execute = block
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(service.execute_cleanup, plan)
        try:
            assert entered.wait(5)
            other = executor.submit(second)
            assert second_started.wait(5)
        finally:
            release.set()
        assert first.result(timeout=5).removed_count == 1
        with pytest.raises(ValueError, match="unknown or no longer available"):
            other.result(timeout=5)
    assert provider.execute_count == 1


def test_cleanup_does_not_block_policy_for_another_area(tmp_path):
    service, provider, policy = _setup(tmp_path)
    other = _Provider(tmp_path / "other.bin")
    other.area_id, other.provider_id = "test.other.area", "test.other.owner"
    service.registry.register(other)
    other_policy = replace(policy, area_id=other.area_id)
    plan = service.preview_cleanup(provider.area_id, policy)
    entered, release = Event(), Event()

    def block():
        entered.set()
        assert release.wait(5)

    provider.before_execute = block
    with ThreadPoolExecutor(max_workers=2) as executor:
        work = executor.submit(service.execute_cleanup, plan)
        try:
            assert entered.wait(5)
            writer = executor.submit(service.save_policy, other_policy)
            assert writer.result(timeout=3) == other_policy
        finally:
            release.set()
        assert work.result(timeout=5).removed_count == 1


def test_claim_is_consumed_before_concurrent_owner_callbacks(tmp_path):
    service, provider, policy = _setup(tmp_path)
    plan = provider.preview_cleanup(provider.area_id, policy)
    claims = CleanupPlanClaims()
    claims.remember(plan, "owner payload")
    entered, release = Event(), Event()

    def first():
        value = claims.claim(plan)
        entered.set()
        assert release.wait(5)
        return value

    with ThreadPoolExecutor(max_workers=2) as executor:
        pending = executor.submit(first)
        try:
            assert entered.wait(5)
            other = executor.submit(claims.claim, plan)
            with pytest.raises(ValueError, match="unknown or no longer available"):
                other.result(timeout=5)
        finally:
            release.set()
        assert pending.result(timeout=5) == "owner payload"


def test_pre_cancelled_inventory_keeps_every_registered_area_visible(tmp_path):
    _, provider, _ = _setup(tmp_path)
    descriptor = provider.descriptors()[0]
    other_area = replace(descriptor, area_id="test.other", coverage_key="test.other")
    provider.descriptors = lambda: (descriptor, other_area)
    registry = DataProviderRegistry()
    registry.register(provider)
    service = DataPrivacyService(registry)
    summary = service.inventory(is_cancelled=lambda: True)
    assert summary.incomplete_area_ids == (provider.area_id, other_area.area_id)
    assert summary.error_area_ids == ()
    assert len(summary.snapshots) == 2
    assert all(item.status is InventoryStatus.CANCELLED for item in summary.snapshots)
