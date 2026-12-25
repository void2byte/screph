from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import time
from typing import Callable

import pytest

from ai_agent.chat.session_retention import (
    AgentSessionStoreChangedError,
)
from ai_agent.history_retention import (
    AgentHistoryStoreChangedError,
)
from data_privacy_center.contracts import (
    CleanupAction,
    CleanupCapability,
    RetentionPolicy,
)
from data_privacy_center.providers.agent import AgentDataProvider
from data_privacy_center.providers.capture import CaptureDataProvider
from data_privacy_center.providers.cv_results import CVResultsDataProvider
from data_privacy_center.providers.diagnostics import (
    DiagnosticsDataProvider,
)
from data_privacy_center.providers.llm_usage import LLMUsageDataProvider
from data_privacy_center.registry import DataProviderRegistry
from data_privacy_center.service import DataPrivacyService
from llm.core.usage import LLMUsageStore, LLMUsageStoreChangedError
from screen_selector.capture.retention import (
    CaptureAutosaveStoreChangedError,
)
from screen_selector.cv.result_store.retention import (
    CVResultStoreChangedError,
)
from screen_selector.cv.result_store.temporal_retention import (
    TemporalRunStoreChangedError,
)
from utils.crash_retention import CrashReportStoreChangedError
from utils.log_retention import LogStoreChangedError


_CLEANUP_FLAGS = (
    "SCREPH_DPC_AGENT_SESSION_CLEANUP_ENABLED",
    "SCREPH_DPC_AGENT_HISTORY_CLEANUP_ENABLED",
    "SCREPH_DPC_LLM_USAGE_CLEANUP_ENABLED",
    "SCREPH_DPC_ROTATED_LOG_CLEANUP_ENABLED",
    "SCREPH_DPC_CRASH_REPORT_CLEANUP_ENABLED",
    "SCREPH_DPC_CV_RESULT_CLEANUP_ENABLED",
    "SCREPH_DPC_TEMPORAL_CV_CLEANUP_ENABLED",
    "SCREPH_DPC_CAPTURE_AUTOSAVE_CLEANUP_ENABLED",
)


@pytest.fixture(autouse=True)
def _enable_cleanup_flows(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "machine"))
    for flag_name in _CLEANUP_FLAGS:
        monkeypatch.setenv(flag_name, "1")


@dataclass
class _CleanupFlow:
    service: DataPrivacyService
    area_id: str
    candidate_present: Callable[[], bool]
    retained_present: Callable[[], bool]
    mutate_candidate: Callable[[], None]
    changed_error: type[Exception]


def _service(provider) -> DataPrivacyService:
    registry = DataProviderRegistry()
    registry.register(provider)
    return DataPrivacyService(registry)


def _policy(area_id: str) -> RetentionPolicy:
    return RetentionPolicy(
        policy_id=f"policy.contract.{area_id}",
        area_id=area_id,
        action=CleanupAction.DELETE,
        max_items=0,
        minimum_retained_items=1,
        grace_period_hours=0,
    )


def _timestamp(days_ago: int) -> str:
    return (
        datetime.now(timezone.utc) - timedelta(days=days_ago)
    ).isoformat()


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def _append_text(path: Path, payload: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(payload)


def _set_age(path: Path, days_ago: int) -> None:
    timestamp = time.time() - days_ago * 24 * 60 * 60
    os.utime(path, (timestamp, timestamp))


def _contains(path: Path, marker: str) -> bool:
    return path.is_file() and marker in path.read_text(encoding="utf-8")


def _build_assistant_sessions(root: Path) -> _CleanupFlow:
    sessions_root = root / "sessions"
    candidate = sessions_root / "session-old"
    retained = sessions_root / "session-new"
    for path, days_ago in ((candidate, 3), (retained, 2)):
        _write_json(path / "session.json", {"session_id": path.name})
        (path / "payload.txt").write_text(path.name, encoding="utf-8")
        for file in path.iterdir():
            _set_age(file, days_ago)
    provider = AgentDataProvider(
        sessions_root=sessions_root,
        history_path=root / "history.jsonl",
    )
    return _CleanupFlow(
        _service(provider),
        provider.sessions_area_id,
        candidate.is_dir,
        retained.is_dir,
        lambda: (candidate / "changed.bin").write_bytes(b"changed"),
        AgentSessionStoreChangedError,
    )


def _build_assistant_history(root: Path) -> _CleanupFlow:
    history_path = root / "history.jsonl"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(
        "\n".join(
            (
                json.dumps(
                    {"id": "old-event", "ts": _timestamp(3)}
                ),
                json.dumps(
                    {"id": "new-event", "ts": _timestamp(2)}
                ),
                "",
            )
        ),
        encoding="utf-8",
    )
    provider = AgentDataProvider(
        sessions_root=root / "sessions",
        history_path=history_path,
    )
    return _CleanupFlow(
        _service(provider),
        provider.history_area_id,
        lambda: _contains(history_path, "old-event"),
        lambda: _contains(history_path, "new-event"),
        lambda: _append_text(
            history_path,
            json.dumps({"id": "changed", "ts": _timestamp(0)}) + "\n",
        ),
        AgentHistoryStoreChangedError,
    )


def _build_llm_usage(root: Path) -> _CleanupFlow:
    usage_path = root / "usage.jsonl"
    usage_path.parent.mkdir(parents=True, exist_ok=True)
    usage_path.write_text(
        "\n".join(
            (
                json.dumps(
                    {
                        "timestamp": time.time() - 3 * 24 * 60 * 60,
                        "feature": "old-event",
                    }
                ),
                json.dumps(
                    {
                        "timestamp": time.time() - 2 * 24 * 60 * 60,
                        "feature": "new-event",
                    }
                ),
                "",
            )
        ),
        encoding="utf-8",
    )
    provider = LLMUsageDataProvider(LLMUsageStore(usage_path))
    return _CleanupFlow(
        _service(provider),
        provider.area_id,
        lambda: _contains(usage_path, "old-event"),
        lambda: _contains(usage_path, "new-event"),
        lambda: _append_text(
            usage_path,
            json.dumps(
                {"timestamp": time.time(), "feature": "changed"}
            )
            + "\n",
        ),
        LLMUsageStoreChangedError,
    )


def _build_rotated_logs(root: Path) -> _CleanupFlow:
    logs_root = root / "logs"
    logs_root.mkdir(parents=True, exist_ok=True)
    candidate = logs_root / "log.txt.1"
    retained = logs_root / "log.txt.2"
    candidate.write_bytes(b"old-log")
    retained.write_bytes(b"new-log")
    _set_age(candidate, 3)
    _set_age(retained, 2)
    provider = DiagnosticsDataProvider(
        logs_root=logs_root,
        crash_root=root / "crash-reports",
        diagnostics_root=root / "diagnostics",
    )
    return _CleanupFlow(
        _service(provider),
        provider.logs_area_id,
        candidate.is_file,
        retained.is_file,
        lambda: candidate.write_bytes(b"changed"),
        LogStoreChangedError,
    )


def _build_crash_reports(root: Path) -> _CleanupFlow:
    crash_root = root / "crash-reports"
    candidate = crash_root / "report-old"
    retained = crash_root / "report-new"
    for path, days_ago in ((candidate, 3), (retained, 2)):
        _write_json(
            path / "session.json",
            {
                "session_id": path.name,
                "updated_at": _timestamp(days_ago),
            },
        )
        (path / "traceback.txt").write_text(path.name, encoding="utf-8")
    provider = DiagnosticsDataProvider(
        logs_root=root / "logs",
        crash_root=crash_root,
        diagnostics_root=root / "diagnostics",
    )
    return _CleanupFlow(
        _service(provider),
        provider.crash_area_id,
        candidate.is_dir,
        retained.is_dir,
        lambda: (candidate / "changed.bin").write_bytes(b"changed"),
        CrashReportStoreChangedError,
    )


def _build_static_cv_results(root: Path) -> _CleanupFlow:
    results_root = root / "results"
    candidate = results_root / "session-old"
    retained = results_root / "session-new"
    for path, days_ago in ((candidate, 3), (retained, 2)):
        _write_json(
            path / "manifests" / "result_manifest.json",
            {
                "json_role": "cv_result_manifest",
                "created_at": _timestamp(days_ago),
                "metadata": {"session_id": path.name},
            },
        )
        (path / "result.bin").write_bytes(path.name.encode("utf-8"))
    provider = CVResultsDataProvider(
        results_root=results_root,
        temporal_root=root / "temporal",
    )
    return _CleanupFlow(
        _service(provider),
        provider.image_area_id,
        candidate.is_dir,
        retained.is_dir,
        lambda: (candidate / "changed.bin").write_bytes(b"changed"),
        CVResultStoreChangedError,
    )


def _build_temporal_cv_results(root: Path) -> _CleanupFlow:
    temporal_root = root / "temporal"
    candidate = temporal_root / "runs" / "run-old"
    retained = temporal_root / "runs" / "run-new"
    references = []
    for path, run_id, days_ago in (
        (candidate, "run-old", 3),
        (retained, "run-new", 2),
    ):
        record_path = path / "run_record.json"
        _write_json(
            record_path,
            {"run_id": run_id, "status": "completed"},
        )
        _set_age(record_path, days_ago)
        (path / "result.bin").write_bytes(run_id.encode("utf-8"))
        references.append(
            {
                "run_id": run_id,
                "record": f"runs/{path.name}/run_record.json",
            }
        )
    _write_json(
        temporal_root / "temporal_run_manifest.json",
        {"schema_version": 1, "run_refs": references},
    )
    provider = CVResultsDataProvider(
        results_root=root / "results",
        temporal_root=temporal_root,
    )
    return _CleanupFlow(
        _service(provider),
        provider.temporal_area_id,
        candidate.is_dir,
        retained.is_dir,
        lambda: (candidate / "changed.bin").write_bytes(b"changed"),
        TemporalRunStoreChangedError,
    )


def _build_capture_autosaves(root: Path) -> _CleanupFlow:
    autosave_root = root / "autosaves"
    candidate = autosave_root / "autosave-old"
    retained = autosave_root / "autosave-new"
    for path, days_ago in ((candidate, 3), (retained, 2)):
        path.mkdir(parents=True, exist_ok=True)
        (path / "frame.bin").write_bytes(path.name.encode("utf-8"))
        _write_json(
            path / "export_manifest.json",
            {
                "json_role": "capture_export_manifest",
                "producer": "Screph",
                "created_at": _timestamp(days_ago),
                "assets": [{"ref": "frame.bin"}],
            },
        )
    provider = CaptureDataProvider(autosave_root=autosave_root)
    return _CleanupFlow(
        _service(provider),
        provider.area_id,
        candidate.is_dir,
        retained.is_dir,
        lambda: (candidate / "changed.bin").write_bytes(b"changed"),
        CaptureAutosaveStoreChangedError,
    )


_FLOW_BUILDERS = (
    _build_assistant_sessions,
    _build_assistant_history,
    _build_llm_usage,
    _build_rotated_logs,
    _build_crash_reports,
    _build_static_cv_results,
    _build_temporal_cv_results,
    _build_capture_autosaves,
)


@pytest.mark.parametrize("build_flow", _FLOW_BUILDERS, ids=lambda item: item.__name__)
def test_direct_owner_adapter_requires_exact_single_use_preview(build_flow, tmp_path):
    flow = build_flow(tmp_path)
    provider = flow.service.registry.cleanup_provider(flow.area_id)
    plan = provider.preview_cleanup(flow.area_id, _policy(flow.area_id))
    for overrides in (
        {"policy_id": "policy.foreign"}, {"policy_revision": 999},
        {"expires_at": "not-a-timestamp"}, {"protected_count": 999},
        {"warnings": ("changed",)},
    ):
        with pytest.raises(ValueError, match="does not match owner preview"):
            provider.execute_cleanup(replace(plan, **overrides))
        assert flow.candidate_present()
        assert flow.retained_present()
    receipt = provider.execute_cleanup(plan)
    assert receipt.removed_count == 1
    with pytest.raises(ValueError, match="unknown or no longer available"):
        provider.execute_cleanup(plan)
    assert not flow.candidate_present()
    assert flow.retained_present()


@pytest.mark.parametrize("build_flow", _FLOW_BUILDERS, ids=lambda item: item.__name__)
def test_direct_owner_failure_consumes_cleanup_preview(build_flow, tmp_path):
    flow = build_flow(tmp_path)
    provider = flow.service.registry.cleanup_provider(flow.area_id)
    plan = provider.preview_cleanup(flow.area_id, _policy(flow.area_id))
    flow.mutate_candidate()
    with pytest.raises(flow.changed_error):
        provider.execute_cleanup(plan)
    with pytest.raises(ValueError, match="unknown or no longer available"):
        provider.execute_cleanup(plan)
    assert flow.candidate_present()
    assert flow.retained_present()


@pytest.mark.parametrize(
    "build_flow",
    _FLOW_BUILDERS,
    ids=lambda item: item.__name__.removeprefix("_build_"),
)
def test_existing_cleanup_flow_is_owner_bound_and_revalidated(
    build_flow,
    tmp_path,
):
    successful = build_flow(tmp_path / "successful")
    plan = successful.service.preview_cleanup(
        successful.area_id,
        _policy(successful.area_id),
    )

    assert plan.candidate_count == 1
    assert successful.candidate_present()
    assert successful.retained_present()
    with pytest.raises(ValueError, match="does not match owner preview"):
        successful.service.execute_cleanup(
            replace(plan, digest="tampered")
        )

    receipt = successful.service.execute_cleanup(plan)

    assert receipt.plan_id == plan.plan_id
    assert receipt.removed_count == 1
    assert receipt.quarantined_count == 0
    assert receipt.failed_count == 0
    assert not successful.candidate_present()
    assert successful.retained_present()

    stale = build_flow(tmp_path / "stale")
    stale_plan = stale.service.preview_cleanup(
        stale.area_id,
        _policy(stale.area_id),
    )
    stale.mutate_candidate()

    with pytest.raises(stale.changed_error):
        stale.service.execute_cleanup(stale_plan)
    assert stale.candidate_present()


def _agent_provider(root: Path):
    return AgentDataProvider(
        sessions_root=root / "sessions",
        history_path=root / "history.jsonl",
    )


def _llm_provider(root: Path):
    return LLMUsageDataProvider(LLMUsageStore(root / "usage.jsonl"))


def _diagnostics_provider(root: Path):
    return DiagnosticsDataProvider(
        logs_root=root / "logs",
        crash_root=root / "crash-reports",
        diagnostics_root=root / "diagnostics",
    )


def _cv_results_provider(root: Path):
    return CVResultsDataProvider(
        results_root=root / "results",
        temporal_root=root / "temporal",
    )


def _capture_provider(root: Path):
    return CaptureDataProvider(autosave_root=root / "autosaves")


_FLAG_CASES = (
    (
        "SCREPH_DPC_AGENT_SESSION_CLEANUP_ENABLED",
        _agent_provider,
        "sessions_area_id",
    ),
    (
        "SCREPH_DPC_AGENT_HISTORY_CLEANUP_ENABLED",
        _agent_provider,
        "history_area_id",
    ),
    (
        "SCREPH_DPC_LLM_USAGE_CLEANUP_ENABLED",
        _llm_provider,
        "area_id",
    ),
    (
        "SCREPH_DPC_ROTATED_LOG_CLEANUP_ENABLED",
        _diagnostics_provider,
        "logs_area_id",
    ),
    (
        "SCREPH_DPC_CRASH_REPORT_CLEANUP_ENABLED",
        _diagnostics_provider,
        "crash_area_id",
    ),
    (
        "SCREPH_DPC_CV_RESULT_CLEANUP_ENABLED",
        _cv_results_provider,
        "image_area_id",
    ),
    (
        "SCREPH_DPC_TEMPORAL_CV_CLEANUP_ENABLED",
        _cv_results_provider,
        "temporal_area_id",
    ),
    (
        "SCREPH_DPC_CAPTURE_AUTOSAVE_CLEANUP_ENABLED",
        _capture_provider,
        "area_id",
    ),
)


@pytest.mark.parametrize(
    "flag_name,provider_factory,area_attribute",
    _FLAG_CASES,
    ids=lambda item: (
        item.removeprefix("SCREPH_DPC_")
        .removesuffix("_CLEANUP_ENABLED")
        .lower()
        if isinstance(item, str)
        else None
    ),
)
def test_disabled_cleanup_flow_falls_back_to_inventory_only(
    flag_name,
    provider_factory,
    area_attribute,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv(flag_name, "0")
    provider = provider_factory(tmp_path)
    area_id = getattr(provider, area_attribute)
    descriptor = next(
        item for item in provider.descriptors() if item.area_id == area_id
    )
    service = _service(provider)

    assert descriptor.cleanup_capability is CleanupCapability.INVENTORY_ONLY
    with pytest.raises(ValueError, match="does not support cleanup"):
        service.preview_cleanup(area_id, _policy(area_id))
