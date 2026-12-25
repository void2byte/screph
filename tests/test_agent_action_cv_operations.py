"""Real Action CV owner/worker lifecycle behind the shared external tool API."""
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionStatus
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import write_connection
from ai_agent.history import AgentHistoryStore
from ai_agent.ui.delegated_execution import DelegatedTaskExecution
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
from screen_selector.capture.application import action_cv_consumer_controller as module
from screen_selector.cv.action_consumer import ActionCvConsumerRunConfig
from tests.test_agent_capture_export_operations import _rpc
from tests.test_ai_agent_capture_action_cv import _FakeCaptureWidget, _FakeSettingsManager


def _fixture(tmp_path, monkeypatch, *, failure=False):
    entered, release = Event(), Event()
    def run_session(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        kwargs["progress_callback"]({"event": "status_projection", "status_projection": {"late": True}})
        if failure:
            raise OSError("late fixture failure")
        return SimpleNamespace(stats={"actions_total": 1}, to_dict=lambda: {
            "stats": {"actions_total": 1}, "fixture_result": "observed"})
    monkeypatch.setattr(module, "run_action_cv_consumer_session", run_session)
    revision = {"timeline_id": "fixture", "timeline_revision": 0, "source_generation": 0}
    owner = module.ActionCvConsumerController(source_revision_reader=lambda: dict(revision))
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(history_path=tmp_path / "history.jsonl",
                                       mirror_project_history=False, auto_save_turn_docs=False))
    widget = _FakeCaptureWidget(source_type="screen", recording_strategy="action_sequence",
                                action_cv_dir=str(tmp_path / "recording"))
    widget.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: dict(revision))
    widget.controller.action_cv_consumer_controller = owner
    widget.controller.start_action_cv_consumer_operation = lambda directory: owner.start_operation(
        directory, config=ActionCvConsumerRunConfig())
    runtime.attach("capture", widget)
    return runtime, owner, revision, entered, release


def _apply(runtime, context, *, identity="launch"):
    request = ActionRequest("capture.create_action_cv_consumer_request", context=context,
                            confirmed=True, request_id=identity)
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    result = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    return request, result


def _approved_proposal(runtime, context, proposal):
    return runtime.apply_action(ActionRequest(proposal["kind"], proposal["input_payload"],
        context=context, confirmed=True, request_id=proposal["action_id"],
        preview_token=proposal["preview_token"]))


@pytest.mark.parametrize("outcome", ["completed", "failed", "cancelled", "source_changed"])
def test_external_http_action_cv_reports_exact_terminal_and_suppresses_late_ui(qtbot, tmp_path, monkeypatch, outcome):
    runtime, owner, revision, entered, release = _fixture(tmp_path, monkeypatch, failure=outcome == "failed")
    finished, progress, errors = [], [], []
    owner.finished.connect(finished.append)
    owner.progress.connect(progress.append)
    owner.error_occurred.connect(errors.append)
    context = AgentContextSnapshot("capture", competence="capture", session_id="action-cv-fixture")
    request = AgentChatRequest("first", context.session_id, "Run Action CV", invocation_context={"competence": "capture"})
    external = ExternalAgentSession(runtime, status_provider=lambda: {})
    external.begin_turn(request, context)
    proposals = []
    external.result.connect(proposals.append)
    server = AuthenticatedLoopbackMcpServer(server_name="action-cv-fixture", catalog=external_catalog, call_tool=external.call)
    try:
        with server:
            connection = tmp_path / "private" / "connection.json"
            write_connection(connection, server.config)
            client = ScrephClient(connection)
            catalog = _rpc(qtbot, client, "screph_catalog", {})
            assert {"capture.create_action_cv_consumer_request", "capture.action_cv_status", "capture.cancel_action_cv"} <= {
                row["name"] for row in catalog["tools"]}
            preview = _rpc(qtbot, client, "screph_call", {"name": "capture.create_action_cv_consumer_request", "arguments": {}})
            assert preview["status"] == "preview" and not owner.is_running
            qtbot.waitUntil(lambda: bool(proposals))
            applied = _approved_proposal(runtime, context, proposals[-1].proposed_actions[0])
            assert applied.status is ActionStatus.APPLIED, applied
            identity = applied.output_payload["job_id"]
            assert applied.output_payload["terminal"] is False
            qtbot.waitUntil(entered.is_set)
            retained = owner._retained_worker
            external.begin_turn(replace(request, request_id="followup"), context)
            if outcome == "cancelled":
                cancelled = _rpc(qtbot, client, "screph_call", {"name": "capture.cancel_action_cv", "arguments": {"job_id": identity}})
                assert cancelled["status"] == "preview"
                qtbot.waitUntil(lambda: len(proposals) == 2)
                result = _approved_proposal(runtime, context, proposals[-1].proposed_actions[0])
                assert result.output_payload["state"] == "cancelling"
                external.begin_turn(replace(request, request_id="terminal"), context)
            if outcome == "source_changed":
                revision["source_generation"] += 1
            release.set()
            qtbot.waitUntil(lambda: not owner.is_running)
            assert retained.native_joined is True
            terminal = _rpc(qtbot, client, "screph_call", {"name": "capture.action_cv_status", "arguments": {"job_id": identity}})
            assert terminal["status"] == "applied", terminal
            payload = terminal["output"]
            assert payload["job_id"] == identity and payload["terminal"] is True and payload["cleanup_complete"] is True
            assert payload["state"] == ("cancelled" if outcome == "source_changed" else outcome)
            assert payload["execution_verified"] is (outcome == "completed")
            assert payload["result"] == ({"stats": {"actions_total": 1}, "fixture_result": "observed"}
                                          if outcome == "completed" else {})
            assert bool(finished) is (outcome == "completed")
            assert bool(errors) is (outcome == "failed")
            if outcome in {"cancelled", "source_changed"}:
                assert not progress
            if outcome == "source_changed":
                assert payload["source_current"] is False
                assert payload["error_code"] == "capture.action_cv_source_changed"
            wrong = _rpc(qtbot, client, "screph_call", {"name": "capture.action_cv_status",
                        "arguments": {"job_id": "ffffffff-ffff-ffff-ffff-ffffffffffff"}})
            assert wrong["error_code"] == "agent.capture.action_cv_not_owned"
    finally:
        release.set()
        external.cancel()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_running)
        qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())


def test_old_and_foreign_operation_ids_never_cancel_a_new_run(qtbot, tmp_path, monkeypatch):
    runtime, owner, _revision, entered, release = _fixture(tmp_path, monkeypatch)
    context = AgentContextSnapshot("capture", competence="capture")
    try:
        _request, first = _apply(runtime, context)
        first_id = first.output_payload["job_id"]
        qtbot.waitUntil(entered.is_set)
        release.set()
        qtbot.waitUntil(lambda: not owner.is_running)

        entered.clear()
        release.clear()
        _request, second = _apply(runtime, context, identity="second")
        second_id = second.output_payload["job_id"]
        assert first_id != second_id
        qtbot.waitUntil(entered.is_set)
        assert owner.cancel_operation(first_id)["state"] == "completed"
        with pytest.raises(ValueError, match="operation_unknown"):
            owner.cancel_operation("foreign")
        adapter = runtime.action_router.adapters["capture"]
        assert adapter.cancel_owned_action_cv("foreign") is None
        assert owner.operation_status(second_id)["state"] == "pending"
        assert not owner._worker._is_cancel_requested()
        adapter.cancel_owned_action_cv(second_id)
        release.set()
        qtbot.waitUntil(lambda: not owner.is_running)
        assert owner.operation_status(second_id)["state"] == "cancelled"
        assert owner.operation_status(first_id)["state"] == "completed"
    finally:
        release.set()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_running)


def test_capture_facade_returns_owner_receipt_and_keeps_config_and_frozen_provider(qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.controller import ScreenCaptureController
    _runtime, owner, _revision, entered, release = _fixture(tmp_path, monkeypatch)
    settings, manager, provider = object(), object(), object()
    facade = SimpleNamespace(
        model=SimpleNamespace(capture_settings=SimpleNamespace(action_cv_consumer_settings=settings)),
        settings_manager=manager, action_cv_consumer_controller=owner,
        _action_cv_consumer_config_from_settings=lambda value: ActionCvConsumerRunConfig(image_privacy_mode="roi_only"),
        _build_action_cv_live_frame_provider=lambda: provider,
        view=SimpleNamespace(set_source_status=lambda text: None), tr=lambda text: text)
    try:
        receipt = ScreenCaptureController.start_action_cv_consumer_operation(
            facade, tmp_path / "recording", action_ids=["one", "one", " two "])
        qtbot.waitUntil(entered.is_set)
        assert receipt["job_id"] == owner._active_operation_id
        assert owner._worker._config.action_ids == ("one", "two")
        assert owner._worker._config.image_privacy_mode == "roi_only"
        assert owner._worker._settings_manager is manager
        assert owner._worker._frame_provider is provider
        release.set()
        qtbot.waitUntil(lambda: not owner.is_running)
        assert owner.operation_status(receipt["job_id"])["state"] == "completed"
    finally:
        release.set()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_running)

@pytest.mark.parametrize("decision", ["complete", "stop", "source_changed", "source_changed_after_finish"])
def test_host_waiter_continues_or_revokes_only_its_exact_action_cv_operation(qtbot, tmp_path, monkeypatch, decision):
    runtime, owner, revision, entered, release = _fixture(tmp_path, monkeypatch)
    host = QWidget()
    qtbot.addWidget(host)
    host.runtime = runtime
    host.context = AgentContextSnapshot("capture", competence="capture")
    host._task_state = SimpleNamespace(task_id="task", phase="ready_to_resume", pending_action_ids=[],
        request=AgentChatRequest("task", "chat", "Run Action CV", metadata={"task_mode": "manual"}),
        decisions=[{"action_id": "launch", "decision": "approved"}])
    resumed, finished = [], []
    owner.finished.connect(finished.append)
    host.views = SimpleNamespace(set_chat_input_enabled=lambda *args, **kwargs: None,
                                 status_label=SimpleNamespace(setText=lambda text: None))
    host._persist_task_state = lambda: None
    host._restore_chat_input_after_terminal_decision = lambda: None
    host._resume_after_confirmation = lambda: resumed.append(True)
    execution = DelegatedTaskExecution(host)
    execution._owner_key = "capture"
    host._delegated_execution = execution
    try:
        request, result = _apply(runtime, host.context)
        identity = result.output_payload["job_id"]
        execution.observe_applied(request, result)
        assert execution.waiter.active and host._task_state.phase == "awaiting_job"
        qtbot.waitUntil(entered.is_set)
        if decision == "stop":
            execution.revoke("stop")
        elif decision == "source_changed":
            revision["source_generation"] += 1
            execution.waiter._poll()
            assert host._task_state.phase == "blocked"
        if decision in {"stop", "source_changed"}:
            assert not execution.waiter.active
            assert owner.operation_status(identity)["state"] == "cancelling"
        release.set()
        qtbot.waitUntil(lambda: not owner.is_running)
        if decision == "source_changed_after_finish":
            revision["source_generation"] += 1
        execution.waiter._poll()
        assert bool(resumed) is (decision == "complete")
        assert bool(finished) is (decision in {"complete", "source_changed_after_finish"})
        if decision == "complete":
            assert host._task_state.decisions[-1]["output"]["cleanup_complete"] is True
        elif decision != "source_changed_after_finish":
            assert owner.operation_status(identity)["state"] == "cancelled"
        else:
            assert host._task_state.phase == "blocked"
            historic = owner.operation_status(identity)
            assert historic["state"] == "completed" and historic["source_current"] is False
    finally:
        release.set()
        execution.revoke("test_cleanup")
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_running)
