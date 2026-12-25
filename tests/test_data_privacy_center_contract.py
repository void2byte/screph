from __future__ import annotations

import os
import time

import pytest

from data_privacy_center.contracts import (
    CleanupAction,
    RetentionPolicy,
)
from data_privacy_center.providers.diagnostics import (
    DiagnosticsDataProvider,
)
from data_privacy_center.registry import DataProviderRegistry
from data_privacy_center.service import DataPrivacyService
from utils.log_retention import LogStoreChangedError


def _service_for_logs(tmp_path) -> tuple[
    DataPrivacyService,
    DiagnosticsDataProvider,
]:
    provider = DiagnosticsDataProvider(
        logs_root=tmp_path / "logs",
        crash_root=tmp_path / "crash-reports",
        diagnostics_root=tmp_path / "diagnostics",
    )
    registry = DataProviderRegistry()
    registry.register(provider)
    return DataPrivacyService(registry), provider


def _old_rotated_log(path, payload: bytes, *, age_days: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    old = time.time() - age_days * 24 * 60 * 60
    os.utime(path, (old, old))


def test_cleanup_preview_execute_rechecks_changed_owner_data(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("SCREPH_DPC_ROTATED_LOG_CLEANUP_ENABLED", "1")
    service, provider = _service_for_logs(tmp_path)
    rotated = provider.logs_root / "log.txt.1"
    retained = provider.logs_root / "log.txt.2"
    _old_rotated_log(rotated, b"before-preview", age_days=3)
    _old_rotated_log(retained, b"protected-newest", age_days=2)
    policy = RetentionPolicy(
        policy_id="policy.test.rotated_logs",
        area_id=provider.logs_area_id,
        action=CleanupAction.DELETE,
        max_items=0,
        minimum_retained_items=0,
        grace_period_hours=0,
    )

    stale_plan = service.preview_cleanup(provider.logs_area_id, policy)
    assert stale_plan.candidate_count == 1
    assert stale_plan.protected_count == 1
    assert rotated.is_file()

    rotated.write_bytes(b"changed-after-preview")
    with pytest.raises(LogStoreChangedError, match="changed after cleanup preview"):
        service.execute_cleanup(stale_plan)
    assert rotated.read_bytes() == b"changed-after-preview"

    current_plan = service.preview_cleanup(provider.logs_area_id, policy)
    receipt = service.execute_cleanup(current_plan)

    assert receipt.plan_id == current_plan.plan_id
    assert receipt.removed_count == 1
    assert receipt.failed_count == 0
    assert rotated.read_bytes() == b"changed-after-preview"
    assert not retained.exists()
