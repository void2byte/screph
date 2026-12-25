"""Publication dialogs and results keep the original project incarnation."""

from dataclasses import fields
from dataclasses import replace
from types import SimpleNamespace
import time
import threading

import pytest
from PySide6.QtWidgets import QDialog, QWidget

from learning_workspace.workflows import job_results, model_delivery as delivery
from runtime.qt_jobs import CancellationToken, CommittedJobValue, JobRequest, JobResult, JobStatus
from training_experiments.model_promotion import PromotedModel, ExportedModelBundle
from training_experiments.result_publication import TrainingRunResult


def _candidate():
    return TrainingRunResult(**{
        field.name: (() if field.name in {"version_diff_summary", "metrics", "execution"}
                     else None if field.name.startswith("parent_") or field.name.startswith("dataset_version_diff")
                     else "run:A" if field.name == "run_id"
                     else "sha256:" + "1" * 64 if "digest" in field.name
                     else "runs/A/" + field.name)
        for field in fields(TrainingRunResult)
    })


def _model():
    return PromotedModel(**{
        field.name: (False if field.name in {"include_in_final_program", "is_active"}
                     else .5 if field.name == "confidence_threshold"
                     else "classification.single_label.v1" if field.name == "task_ref"
                     else "model:A" if field.name == "model_id" else "A")
        for field in fields(PromotedModel)
    })


@pytest.fixture
def owner(tmp_path, qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    binding = SimpleNamespace(project_ref="project:A", project_generation=1)
    window.temporal_project_context_provider = lambda: binding
    project = tmp_path / "A.json"
    project.write_text("{}")
    calls, starts = [], []
    workspace = SimpleNamespace(
        _main_window=window, _artifacts=SimpleNamespace(root_dir=tmp_path / "A" / "artifacts"),
        _scope_identity="scope:A", _scope_root=tmp_path / "A", _store=None,
        _canvas_controller=SimpleNamespace(current_project_file_path=str(project)),
        _job_controller=SimpleNamespace(is_running=False, active_request=None, start=lambda *a, **kw: starts.append(a)),
        _current_final_evaluation=None, _connect_voice_input_requests=lambda _: None,
        _model_delivery_attempt=None, _model_delivery_dispatch_attempt=None,
        _model_delivery_attempts={}, _job_terminal_revision=0, _pending_promotion_candidate=None,
        _pending_export_model=None, _model_delivery_receipts=[], _job_kind="",
        _ensure_project_scope=lambda: None, _show_operation_failure=lambda m: calls.append(("error", m)),
        _set_model_job_busy=lambda v: calls.append(("busy", v)),
        _set_project_snapshot_enabled=lambda v: calls.append(("snapshot-enabled", v)),
        training_panel=SimpleNamespace(set_status_message=lambda m: calls.append(("status", m)),
                                      set_candidate=lambda v: calls.append(("candidate", v))),
        _refresh_promoted_models=lambda: calls.append(("refresh",)),
        project_map_lineage_changed=SimpleNamespace(emit=lambda: calls.append(("map",))),
        _promotion_job=lambda request, token: request,
        _export_job=lambda model, root, destination, token: (model, root, destination),
        _project_snapshot_job=lambda path, scope, destination, token: (path, scope, destination),
    )
    workspace._project_scope_identity = lambda: workspace._scope_identity
    def switch():
        binding.project_ref = "project:B"
        binding.project_generation += 1
        workspace._scope_identity = "scope:B"
        workspace._artifacts = SimpleNamespace(root_dir=tmp_path / "B" / "artifacts")
        workspace._scope_root = tmp_path / "B"
        workspace._canvas_controller.current_project_file_path = str(tmp_path / "B.json")
    window.statusBar = lambda: SimpleNamespace(showMessage=lambda *a: calls.append(("bar", a)))
    monkeypatch.setattr(delivery.QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    class Dialog:
        def __init__(self, **kw): pass
        def exec(self): return QDialog.DialogCode.Accepted
        def values(self): return SimpleNamespace(name="A model", model_description="", intended_use="",
                                               confidence_threshold=.5, note="")
    monkeypatch.setattr(delivery, "ModelPromotionDialog", Dialog)
    return workspace, calls, starts, switch, binding


def _request(workspace, operation):
    if operation == "promote-model":
        delivery.request_model_promotion(workspace, _candidate())
    elif operation == "export-model":
        delivery.request_model_export(workspace, _model())
    else:
        delivery.request_project_snapshot(workspace)


@pytest.mark.parametrize("operation", ["promote-model", "export-model", "project-snapshot"])
@pytest.mark.parametrize("phase", ["dialog", "busy", "status"])
def test_project_switch_before_dispatch_never_retargets_publication(owner, monkeypatch, operation, phase):
    workspace, calls, starts, switch, _ = owner
    if phase == "dialog":
        if operation == "promote-model":
            monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", lambda _: (
                switch(), QDialog.DialogCode.Accepted)[1])
        else:
            monkeypatch.setattr(delivery.QFileDialog, "getExistingDirectory", lambda *a: (
                switch(), "destination")[1])
    elif phase == "busy":
        workspace._set_model_job_busy = lambda _: switch()
        workspace._set_project_snapshot_enabled = lambda _: switch()
    elif operation == "project-snapshot":
        workspace._main_window.statusBar = lambda: SimpleNamespace(showMessage=lambda *a: switch())
    else:
        workspace.training_panel.set_status_message = lambda _: switch()
    _request(workspace, operation)
    assert not starts
    assert not [call for call in calls if call[0] == "error"]


@pytest.mark.parametrize("operation", ["promote-model", "export-model", "project-snapshot"])
def test_dispatched_work_uses_origin_and_stale_commit_is_retained(owner, operation):
    workspace, calls, starts, switch, _ = owner
    origin_root = str(workspace._artifacts.root_dir)
    origin_scope = workspace._scope_root
    origin_path = workspace._canvas_controller.current_project_file_path
    _request(workspace, operation)
    assert len(starts) == 1
    origin = workspace._model_delivery_attempt
    switch()
    payload = starts[0][1](None, None)
    if operation == "promote-model":
        assert payload.artifact_root == origin_root
    elif operation == "export-model":
        assert payload[1] == origin_root
    else:
        assert payload[:2] == (origin_path, origin_scope)
    calls.clear()
    request = JobRequest("job:A", origin.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.STALE, value="committed A receipt", committed=True)
    job_results.on_job_finished(workspace, result)
    assert workspace._model_delivery_receipts == [(origin, result)]
    assert not calls


@pytest.mark.parametrize("operation", ["promotion", "export", "snapshot"])
def test_worker_returns_commit_marker_after_owner_commits(owner, monkeypatch, operation):
    workspace, _, _, _, _ = owner
    request = JobRequest("job:A", operation, 1, "A", time.monotonic(), None)
    token = CancellationToken(request)
    receipt = "committed owner receipt"
    def commit(*args, **kw):
        token.cancel("late Stop")
        return receipt
    if operation == "promotion":
        monkeypatch.setattr(delivery, "promote_candidate", commit)
        result = delivery.promotion_job(None, token)
    elif operation == "export":
        monkeypatch.setattr(delivery, "export_promoted_model", commit)
        result = delivery.export_job(None, None, None, token)
    else:
        monkeypatch.setattr(delivery, "export_learning_project_snapshot", commit)
        result = delivery.project_snapshot_job(None, None, None, token)
    assert isinstance(result, CommittedJobValue) and result.value == receipt


@pytest.mark.parametrize("change", ["ABA", "artifact_owner", "generation"])
def test_return_to_same_project_does_not_restore_dialog_authority(owner, monkeypatch, change):
    workspace, _, starts, switch, binding = owner
    def accept(_):
        if change == "ABA":
            artifacts, scope, path = workspace._artifacts, workspace._scope_root, workspace._canvas_controller.current_project_file_path
            switch()
            binding.project_ref = "project:A"
            binding.project_generation += 1
            workspace._artifacts, workspace._scope_root = artifacts, scope
            workspace._scope_identity = "scope:A"
            workspace._canvas_controller.current_project_file_path = path
        elif change == "generation":
            binding.project_generation += 2
        else:
            workspace._artifacts = SimpleNamespace(root_dir=workspace._artifacts.root_dir)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", accept)
    _request(workspace, "promote-model")
    assert not starts


def test_snapshot_file_change_in_dialog_blocks_mixed_source(owner, monkeypatch):
    workspace, _, starts, _, _ = owner
    def choose(*args):
        workspace._canvas_controller.current_project_file_path += ".other"
        return "destination"
    monkeypatch.setattr(delivery.QFileDialog, "getExistingDirectory", choose)
    _request(workspace, "project-snapshot")
    assert not starts


def test_completion_callback_switch_retains_receipt_without_projecting_further(owner):
    workspace, calls, _, switch, _ = owner
    _request(workspace, "promote-model")
    origin = workspace._model_delivery_attempt
    calls.clear()
    workspace._set_model_job_busy = lambda _: switch()
    request = JobRequest("job:A", workspace._model_delivery_attempt.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED, value=_model(), committed=True)
    job_results.on_job_finished(workspace, result)
    assert workspace._model_delivery_receipts == [(origin, result)]
    assert not calls


def test_current_commit_updates_current_project(owner):
    workspace, calls, _, _, _ = owner
    _request(workspace, "promote-model")
    calls.clear()
    request = JobRequest("job:A", workspace._model_delivery_attempt.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED, value=replace(_model(), is_active=True), committed=True)
    job_results.on_job_finished(workspace, result)
    assert [call[0] for call in calls] == ["busy", "candidate", "map", "refresh", "status"]
    assert workspace._model_delivery_receipts[0][1] is result


def test_project_switch_during_map_notification_revokes_catalog_refresh(owner):
    workspace, calls, _, switch, _ = owner
    _request(workspace, "promote-model")
    attempt = workspace._model_delivery_attempt
    workspace.project_map_lineage_changed.emit = switch
    calls.clear()
    request = JobRequest("job:A", attempt.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED, value=_model(), committed=True)
    job_results.on_job_finished(workspace, result)
    assert [call[0] for call in calls] == ["busy", "candidate"]
    assert workspace._model_delivery_receipts == [(attempt, result)]


def test_busy_callback_does_not_enable_another_project_dataset(owner):
    workspace, calls, _, switch, _ = owner
    workspace.training_panel.set_running = lambda _: switch()
    workspace.dataset_panel = SimpleNamespace(setEnabled=lambda _: calls.append(("dataset-enabled",)))
    delivery.set_model_job_busy(workspace, False)
    assert not calls


@pytest.mark.parametrize("operation", ["promote-model", "export-model", "project-snapshot"])
def test_dispatch_error_callback_switch_does_not_notify_another_project(owner, operation):
    workspace, calls, _, switch, _ = owner
    def fail(*args, **kwargs):
        raise RuntimeError("dispatch failed")
    workspace._job_controller.start = fail
    workspace._set_model_job_busy = lambda busy: switch() if not busy else None
    workspace._set_project_snapshot_enabled = lambda enabled: switch() if enabled else None
    _request(workspace, operation)
    assert not workspace._model_delivery_attempts
    assert not [call for call in calls if call[0] == "error"]


def _finish_export(workspace):
    attempt = workspace._model_delivery_attempt
    request = JobRequest("inner-job", attempt.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED,
                       value=ExportedModelBundle("model:A", "A/export", ("export.json",)), committed=True)
    job_results.on_job_finished(workspace, result)


@pytest.mark.parametrize("phase", ["busy", "status"])
def test_nested_same_project_terminal_does_not_revive_outer_admission(owner, phase):
    workspace, calls, starts, _, _ = owner
    entered = []
    def callback(*args):
        if entered:
            return
        entered.append(True)
        _request(workspace, "export-model")
        _finish_export(workspace)
    if phase == "busy":
        workspace._set_model_job_busy = callback
    else:
        workspace.training_panel.set_status_message = callback
    _request(workspace, "promote-model")
    assert len(starts) == 1 and starts[0][0].startswith("learning.model.export:")
    assert not workspace._model_delivery_attempts
    assert workspace._job_kind == ""


def test_old_completion_cannot_overwrite_new_same_project_terminal(owner):
    workspace, calls, _, _, _ = owner
    _request(workspace, "promote-model")
    outer = workspace._model_delivery_attempt
    entered = []
    def busy(value):
        if not value and not entered:
            entered.append(True)
            _request(workspace, "export-model")
            _finish_export(workspace)
    workspace._set_model_job_busy = busy
    calls.clear()
    request = JobRequest("outer-job", outer.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED, value=_model(), committed=True)
    job_results.on_job_finished(workspace, result)
    assert not [call for call in calls if call[0] in {"candidate", "refresh"}]
    assert len(workspace._model_delivery_receipts) == 2
    assert workspace._model_delivery_receipts[0] == (outer, result)


def test_native_started_then_raised_keeps_original_attempt_for_eventual_receipt(owner, qtbot, monkeypatch):
    import runtime.qt_jobs as jobs
    workspace, calls, _, switch, _ = owner
    controller = jobs.QtJobController()
    workspace._job_controller = controller
    controller.finished.connect(lambda result: job_results.on_job_finished(workspace, result))
    entered, release = threading.Event(), threading.Event()
    def publish(request, token):
        entered.set()
        assert release.wait(3)
        return CommittedJobValue(_model())
    workspace._promotion_job = publish
    original_start = jobs._JobThread.start
    def start_then_raise(thread):
        original_start(thread)
        assert entered.wait(3)
        raise RuntimeError("native start raised after launch")
    monkeypatch.setattr(jobs._JobThread, "start", start_then_raise)
    try:
        _request(workspace, "promote-model")
        attempt = workspace._model_delivery_attempt
        assert workspace._model_delivery_attempts[attempt.operation] is attempt
        assert controller.is_running
        switch()
        calls.clear()
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(workspace._model_delivery_receipts), timeout=5000)
    assert workspace._model_delivery_receipts[0][0] is attempt
    assert workspace._model_delivery_receipts[0][1].committed
    assert not calls and not controller.is_running
    assert not workspace._model_delivery_attempts


@pytest.mark.parametrize("operation", ["promote-model", "export-model", "project-snapshot"])
def test_nested_same_project_modal_retires_only_outer_intent(owner, monkeypatch, operation):
    workspace, _, starts, _, _ = owner
    entered, intents = [], []
    def modal(*args):
        if not entered:
            entered.append(True)
            intents.append(workspace._model_delivery_attempt)
            assert workspace._job_kind == ""
            _request(workspace, "export-model")
            _finish_export(workspace)
        return "destination"
    if operation == "promote-model":
        monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", lambda _: (
            modal(), QDialog.DialogCode.Accepted)[1])
    else:
        monkeypatch.setattr(delivery.QFileDialog, "getExistingDirectory", modal)
    _request(workspace, operation)
    assert len(starts) == 1 and starts[0][0].startswith("learning.model.export:")
    assert workspace._model_delivery_attempt is not intents[0]
    assert not workspace._model_delivery_attempts and workspace._job_kind == ""


@pytest.mark.parametrize("operation", ["promote-model", "export-model", "project-snapshot"])
@pytest.mark.parametrize("outcome", ["cancel", "error"])
def test_modal_retirement_preserves_other_job_kind_and_latest_intent(owner, monkeypatch, operation, outcome):
    workspace, calls, starts, _, _ = owner
    workspace._job_kind = "other-job-kind"
    intents = []
    def modal(*args):
        intents.append(workspace._model_delivery_attempt)
        assert workspace._job_kind == "other-job-kind"
        assert workspace._model_delivery_dispatch_attempt is None
        if outcome == "error":
            raise RuntimeError("modal failed")
        return ""
    if operation == "promote-model":
        monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", lambda _: (
            modal(), QDialog.DialogCode.Rejected)[1])
    else:
        monkeypatch.setattr(delivery.QFileDialog, "getExistingDirectory", modal)
    _request(workspace, operation)
    assert not starts and not workspace._model_delivery_attempts
    assert workspace._model_delivery_attempt is intents[0]
    assert workspace._job_kind == "other-job-kind"
    assert [call[0] for call in calls] == (["error"] if outcome == "error" else [])


def _finish_generic(workspace, calls):
    workspace._job_kind = "pretrained-weights-install"
    workspace._finish_pretrained_weights_install = lambda _: calls.append(("generic-terminal",))
    request = JobRequest("generic-job", "generic.install", 1, "A", time.monotonic(), None)
    job_results.on_job_finished(workspace, JobResult(request, JobStatus.SUCCEEDED))


@pytest.mark.parametrize("operation", ["promote-model", "export-model", "project-snapshot"])
@pytest.mark.parametrize("phase", ["dialog", "busy", "status"])
def test_generic_terminal_inside_callback_revokes_outer_dispatch(owner, monkeypatch, operation, phase):
    workspace, calls, starts, _, _ = owner
    def callback(*args):
        _finish_generic(workspace, calls)
        return "destination"
    if phase == "dialog":
        if operation == "promote-model":
            monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", lambda _: (
                callback(), QDialog.DialogCode.Accepted)[1])
        else:
            monkeypatch.setattr(delivery.QFileDialog, "getExistingDirectory", callback)
    elif phase == "busy":
        workspace._set_model_job_busy = callback
        workspace._set_project_snapshot_enabled = callback
    elif operation == "project-snapshot":
        workspace._main_window.statusBar = lambda: SimpleNamespace(showMessage=callback)
    else:
        workspace.training_panel.set_status_message = callback
    _request(workspace, operation)
    assert not starts and not workspace._model_delivery_attempts
    assert workspace._job_terminal_revision == 1
    assert calls.count(("generic-terminal",)) == 1


def test_generic_terminal_inside_completion_revokes_remaining_projection(owner):
    workspace, calls, _, _, _ = owner
    _request(workspace, "promote-model")
    attempt = workspace._model_delivery_attempt
    workspace._set_model_job_busy = lambda _: _finish_generic(workspace, calls)
    calls.clear()
    request = JobRequest("outer-job", attempt.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED, value=_model(), committed=True)
    job_results.on_job_finished(workspace, result)
    assert calls == [("generic-terminal",)]
    assert workspace._job_terminal_revision == 2
    assert workspace._model_delivery_receipts == [(attempt, result)]


def test_generic_terminal_inside_busy_helper_does_not_enable_dataset(owner):
    workspace, calls, _, _, _ = owner
    workspace.training_panel.set_running = lambda _: _finish_generic(workspace, calls)
    workspace.dataset_panel = SimpleNamespace(setEnabled=lambda _: calls.append(("dataset-enabled",)))
    delivery.set_model_job_busy(workspace, False)
    assert calls == [("generic-terminal",)]


@pytest.mark.parametrize("outcome", ["cancel", "error"])
def test_outer_modal_retirement_keeps_nested_running_attempt(owner, monkeypatch, outcome):
    workspace, calls, starts, _, _ = owner
    inner = []
    def modal(_):
        _request(workspace, "export-model")
        attempt = workspace._model_delivery_attempt
        inner.append(attempt)
        workspace._job_controller.is_running = True
        workspace._job_controller.active_request = JobRequest(
            "inner-job", attempt.operation, 1, "A", time.monotonic(), None)
        if outcome == "error":
            raise RuntimeError("outer modal failed")
        return QDialog.DialogCode.Rejected
    monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", modal)
    _request(workspace, "promote-model")
    attempt = inner[0]
    assert len(starts) == 1 and starts[0][0] == attempt.operation
    assert workspace._model_delivery_attempts == {attempt.operation: attempt}
    assert workspace._model_delivery_dispatch_attempt is attempt
    assert workspace._job_kind == "export-model"
    assert not [call for call in calls if call[0] == "error"]


def test_cancelled_new_modal_intent_still_revokes_old_completion(owner, monkeypatch):
    workspace, calls, _, _, _ = owner
    _request(workspace, "promote-model")
    old = workspace._model_delivery_attempt
    monkeypatch.setattr(delivery.ModelPromotionDialog, "exec", lambda _: QDialog.DialogCode.Rejected)
    workspace._set_model_job_busy = lambda _: _request(workspace, "promote-model")
    calls.clear()
    request = JobRequest("old-job", old.operation, 1, "A", time.monotonic(), None)
    result = JobResult(request, JobStatus.SUCCEEDED, value=_model(), committed=True)
    job_results.on_job_finished(workspace, result)
    assert workspace._model_delivery_attempt is not old
    assert not workspace._model_delivery_attempts
    assert workspace._model_delivery_receipts == [(old, result)]
    assert not calls
