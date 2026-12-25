"""The Session attachment, logical task, current request and chat have different lifetimes."""
from dataclasses import replace

import pytest

from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.runtime_session import history_scope, same_history_scope


def _request(turn="first", conversation="chat", **changes):
    metadata = {
        "runtime_workbench": True,
        "runtime_workbench_owner_id": "port",
        "runtime_workbench_session_id": "program",
        "runtime_workbench_target_instance_id": "target",
        "runtime_workbench_attachment_generation": 1,
        "runtime_workbench_revision": 5,
        **changes,
    }
    return AgentChatRequest(turn, conversation, "inspect", context_snapshot={"payload": {
        "source": "runtime_workbench", "session_id": conversation, "metadata": metadata}})


def _resumable():
    state = AgentTaskState()
    state.begin(_request(), {})
    state.observe(AgentChatResult("first", "chat", "awaiting_confirmation",
        proposed_actions=({"action_id": "check"},), diagnostics={"code": "agent.tool_action_prepared"}))
    assert state.decide("check", decision="user_edited")
    return state


def test_logical_task_survives_turn_and_program_progress_not_new_submission():
    state = _resumable()
    resumed = state.resume(_request("second", runtime_workbench_revision=6))
    record = state.snapshot()
    assert (record["task_id"], record["request_id"], record["conversation_id"]) == ("first", "second", "chat")
    assert record["runtime_session"] == {
        "session_id": "program", "target_instance_id": "target", "owner_id": "port", "attachment_generation": 1}
    state.observe(AgentChatResult("second", "other-chat", "completed"))
    state.observe(AgentChatResult("first", "chat", "failed"))
    assert state.phase == "running"
    state.observe(AgentChatResult("second", "chat", "completed"))
    assert state.phase == "completed"
    state.begin(replace(resumed, request_id="next-task"), {})
    assert state.task_id == "next-task" and state.snapshot()["conversation_id"] == "chat"
    assert not state.decisions
    state.cancel()
    assert state.phase == "cancelled"
    state.begin(AgentChatRequest("unrelated", "ordinary", "work"), {})
    assert "runtime_session" not in state.snapshot()


@pytest.mark.parametrize("next_request, reason", [
    (_request("second", "other-chat"), "task_conversation_changed"),
    (_request("second", runtime_workbench_owner_id="new"), "task_runtime_changed"),
    (_request("second", runtime_workbench_attachment_generation=2), "task_runtime_changed"),
    (_request("second", runtime_workbench_target_instance_id="other"), "task_runtime_changed"),
    (_request("second", runtime_workbench_session_id="other"), "task_runtime_changed"),
    (_request("second", runtime_workbench_attachment_generation=True), "context_mismatch"),
    (AgentChatRequest("second", "chat", "work"), "task_runtime_changed"),
])
def test_continuation_does_not_follow_a_replaced_or_missing_owner(next_request, reason):
    state = _resumable()
    with pytest.raises(ValueError, match=reason):
        state.resume(next_request)
    assert state.phase == "blocked" and state.request.request_id == "first"
    state.observe(AgentChatResult("first", "chat", "completed"))
    assert state.phase == "blocked"
    with pytest.raises(ValueError, match="task_not_resumable"):
        state.resume(_request("third"))


def test_history_is_local_to_project_mode_target_or_one_projectless_owner():
    def history(**changes):
        metadata = _request(**changes).context_snapshot["payload"]["metadata"]
        return {"surface": "runtime_workbench", "runtime_history": history_scope(metadata)}

    project = dict(runtime_workbench_project_id="project", runtime_workbench_program_mode="general")
    current = history(**project)
    assert same_history_scope(current, history(**project, runtime_workbench_owner_id="replacement"))
    for key in (*project, "runtime_workbench_target_instance_id"):
        assert not same_history_scope(current, history(**{**project, key: "different"}))
    assert not same_history_scope(current, {"surface": "workspace"})
    assert not same_history_scope(current, {"surface": "runtime_workbench"})
    assert not same_history_scope(current, history())
    assert not same_history_scope(history(), history(runtime_workbench_owner_id="unrelated"))
    assert same_history_scope(history(), history())
