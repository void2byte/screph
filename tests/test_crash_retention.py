from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from utils import crash_retention as module


def _report(root, *, exit_code=None):
    path = root / "report"
    path.mkdir(parents=True)
    timestamp = datetime.fromtimestamp(1000, timezone.utc).isoformat()
    payload = {"session_id": path.name, "pid": 123, "state": "handled_exception",
               "started_at": timestamp, "updated_at": timestamp}
    if exit_code is not None:
        payload["exit_code"] = exit_code
    (path / "session.json").write_text(json.dumps(payload), "utf-8")
    return path


@pytest.mark.parametrize("process_state", ["running", "recycled", "inaccessible", "exited"])
def test_retention_protects_other_live_process_reports(monkeypatch, tmp_path, process_state):
    report = _report(tmp_path, exit_code=0 if process_state == "exited" else None)
    def process(_pid):
        if process_state == "inaccessible":
            raise module.psutil.AccessDenied(123)
        return SimpleNamespace(create_time=lambda: 2000 if process_state == "recycled" else 900)
    monkeypatch.setattr(module.psutil, "Process", process)
    plan = module.preview_crash_report_prune(
        tmp_path, max_reports=0, minimum_retained=0, grace_period_hours=0, now=5000,
    )
    protected = process_state in {"running", "inaccessible"}
    assert plan.candidate_count == (0 if protected else 1)
    if protected:
        assert ("active_process", (report.name,)) in plan.protected
    assert report.is_dir()


def test_retention_rechecks_process_liveness_before_mutating(monkeypatch, tmp_path):
    report = _report(tmp_path)
    alive = False
    monkeypatch.setattr(module, "_report_has_live_process", lambda _path: alive)
    plan = module.preview_crash_report_prune(
        tmp_path, max_reports=0, minimum_retained=0, grace_period_hours=0, now=5000,
    )
    assert plan.candidate_count == 1
    alive = True
    with pytest.raises(module.CrashReportStoreChangedError, match="running process"):
        module.execute_crash_report_prune(plan, tmp_path, now=5001)
    assert report.is_dir()
    assert not (tmp_path / ".retention_quarantine").exists()


@pytest.mark.parametrize("options", [{"now": float("nan")}, {"ttl_seconds": float("inf")}, {"ttl_seconds": -1}])
def test_retention_rejects_invalid_time_limits(tmp_path, options):
    with pytest.raises(ValueError, match="finite"):
        module.preview_crash_report_prune(tmp_path, max_reports=0, **options)
