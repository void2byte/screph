"""Production Workspace review -> owner waiter -> external continuation.

Only the Action CV computation is controlled; the host never receives a
synthetic status provider, direct owner apply or manually created next turn.
"""
import pytest

from ai_agent import AgentContextSnapshot
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.external.client import ScrephClient
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_agent_action_cv_operations import _fixture
from tests.test_agent_external_session import isolated_external_environment, remote, payload


@pytest.mark.parametrize("mode,permission,outcome", [
    ("manual", "confirm", "complete"),
    ("delegated", "full_access", "complete"),
    ("manual", "confirm", "reject"),
    ("delegated", "full_access", "stop"),
    ("manual", "confirm", "source_changed"),
])
def test_external_host_review_job_and_guarded_continuation(qtbot, tmp_path, monkeypatch, mode, permission, outcome):
    runtime, owner, revision, entered, release = _fixture(tmp_path, monkeypatch)
    runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "custom")
    runtime.settings_manager.set_setting("codex_agent.permission_mode", permission)
    context = AgentContextSnapshot("capture", competence="capture", session_id="host-job")
    window = AgentWorkspaceWindow(runtime=runtime, context=context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    qtbot.addWidget(window)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData(mode))
    window.views.task_edit.setPlainText("Process this recording and report the actual owner result.")
    window.views.codex_desktop_btn.click()
    session = window._chat_execution.external
    assert session is not None
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        first_request = session.request.request_id
        assert session.request.metadata["permission_mode"] == permission
        result = payload(remote(qtbot, lambda: client.call("capture.create_action_cv_consumer_request", {})))
        assert result["status"] == "preview"
        # Action CV is outside the automatic project grant even in full_access.
        qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation")
        assert not entered.is_set()
        record = next(row for row in window.store.load_actions()
            if row.get("metadata", {}).get("phase") == "proposed_action"
            and row.get("action_kind") == "capture.create_action_cv_consumer_request")
        if outcome == "reject":
            window._reject_action_record(record)
            assert not entered.is_set() and not window._delegated_execution.waiter.active
            assert window._task_state.phase in {"cancelled", "blocked"}
            assert session.request.request_id == first_request and not session.waiting
            return
        window._approve_action_record(record)
        qtbot.waitUntil(entered.is_set)
        waiter = window._delegated_execution.waiter
        assert waiter.active and window._task_state.phase == "awaiting_job"
        observation = waiter.observation
        job_id = observation["arguments"]["job_id"]
        state = payload(remote(qtbot, client.status))
        assert state["ready"] is False and state["task"]["phase"] == "awaiting_job"
        assert session.request.request_id == first_request
        if outcome == "stop":
            window.stop_task()
            assert owner.operation_status(job_id)["state"] == "cancelling"
            assert session.closed.is_set() and not waiter.active
        elif outcome == "source_changed":
            revision["source_generation"] += 1
        release.set()
        qtbot.waitUntil(lambda: not owner.is_running, timeout=15000)
        if outcome == "complete":
            qtbot.waitUntil(lambda: session.waiting and window._task_state.phase == "running"
                and session.request.request_id != first_request, timeout=15000)
            context = payload(remote(qtbot, client.context))
            receipt = next(row for row in context["task_memory"]["decisions"] if row.get("decision") == "job_observed")
            assert receipt["kind"] == "capture.action_cv_status"
            assert receipt["output"]["job_id"] == job_id
            assert receipt["output"]["state"] == "completed" and receipt["output"]["terminal"] is True
            assert receipt["output"]["cleanup_complete"] is True
            assert receipt["output"]["result"]["fixture_result"] == "observed"
        else:
            qtbot.waitUntil(lambda: not waiter.active, timeout=15000)
            assert session.request.request_id == first_request and not session.waiting
            if outcome == "source_changed":
                assert window._task_state.phase == "blocked"
                assert owner.operation_status(job_id)["source_current"] is False
    finally:
        release.set()
        window.stop_task()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_running, timeout=15000)
        qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=15000)
        window.close()
