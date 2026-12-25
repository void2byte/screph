from types import SimpleNamespace

import pytest

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from ai_agent.ui.delegated_execution import DelegatedTaskExecution
from tests.test_ai_agent_task_job_wait import make_wait


@pytest.mark.parametrize("state", ["completed", "failed", "cancelled"])
def test_export_terminal_outcome_is_an_owner_receipt(qtbot, state):
    _window, waiter, completed, failures = make_wait(qtbot, "capture.export_status", [
        {"state": "running", "job_id": "export"},
        {"state": state, "job_id": "export", "written_count": 2 if state == "completed" else 0},
    ])
    waiter.start("capture.export_status", {"job_id": "export"})
    waiter._poll()
    assert waiter.active and not completed
    waiter._poll()
    assert not waiter.active and not failures
    assert completed[0]["output"]["state"] == state


@pytest.mark.parametrize("reason", ["agent.delegation_action_outside_scope", "stop", "source_changed"])
def test_manual_review_can_observe_its_job_without_restoring_auto_authority(qtbot, reason):
    window, _waiter, _completed, _failures = make_wait(qtbot, "capture.export_status", [])
    execution = DelegatedTaskExecution(window)
    previous = SimpleNamespace(revoked_reason=reason)
    execution.grant = previous
    window._task_state = SimpleNamespace(
        request=AgentChatRequest("task", "session", "Export frames", metadata={
            "task_mode": "delegated", "delegated_task": {"revoked_reason": reason}}),
        decisions=[{"action_id": "export", "decision": "approved"}],
    )
    execution.accept_manual_scope(ActionRequest("capture.export_frames_png", request_id="export"),
        ActionResult(ActionStatus.APPLIED, "capture.export_frames_png", "capture"))
    if reason == "agent.delegation_action_outside_scope":
        assert execution.grant is None
        assert window._task_state.request.metadata["task_mode"] == "manual"
        assert "delegated_task" not in window._task_state.request.metadata
    else:
        assert execution.grant is previous
        assert window._task_state.request.metadata["task_mode"] == "delegated"


def test_dependency_job_waits_through_cleanup_and_preserves_terminal_receipt(qtbot):
    _window, waiter, completed, failures = make_wait(qtbot, "runtime_dependency.job_status", [
        {"state": "cleanup_pending", "job_id": "dependency", "cleanup_complete": False},
        {"state": "succeeded", "job_id": "dependency", "cleanup_complete": True,
         "install_result": {"code": "installed", "ok": True}},
    ])
    waiter.start("runtime_dependency.job_status", {"job_id": "dependency"})
    waiter._poll()
    assert waiter.active and not completed
    waiter._poll()
    assert not waiter.active and not failures
    assert completed[0]["output"]["install_result"]["code"] == "installed"


def test_cancellation_error_still_revokes_waiter(qtbot, caplog):
    _window, waiter, completed, _failures = make_wait(qtbot, "capture.export_status", [])
    waiter.start("capture.export_status", {"job_id": "export"})
    def fail_cancel(job_id):
        assert job_id == "export"
        raise RuntimeError("owner changed")
    waiter._adapter.cancel_owned_export = fail_cancel
    waiter.cancel(cancel_owner=True)
    assert not waiter.active and not completed
    waiter._poll()
    assert "agent.job_cancel_unconfirmed" in caplog.text
