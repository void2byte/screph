"""Failed Save keeps partial-commit evidence in task status, tools and history."""

import json

import pytest

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.contracts import ActionRequest, ActionResult
from ai_agent.history import AgentHistoryStore
from ai_agent.redaction import RedactionPolicy
from ai_agent.tools.service import AgentApplicationToolService
from tests.test_ai_agent_element_commands import commands as commands_fixture

commands = commands_fixture
SECRET = "test-secret-should-never-leave-owner"


def failed_save(*, committed=True):
    return ActionResult.failed(
        kind="project.save_current", competence="project_data",
        code="agent.project_workflow.save_failed", message="Canonical saved; export failed.",
        details={"canonical_committed": committed,
                 "saved_project_path": "C:/private/project/canonical.json" if committed else "",
                 "save_diagnostics": {"stage": "export_validation", "access_token": SECRET,
                                      "message": f"Validator rejected output; token={SECRET}"},
                 "unrelated_owner_token": "not-a-continuation-authority"},
    )


def decide(result):
    state = AgentTaskState()
    state.begin(AgentChatRequest("task", "session", "Save the project"), {})
    state.phase = "awaiting_confirmation"
    state.pending_action_ids.add("save-action")
    assert not state.decide("save-action", decision="approved", result=result, retry_blocked=True)
    return state, state.snapshot()["decisions"][0]


@pytest.mark.parametrize("committed", [True, False])
def test_failed_save_task_status_retains_redacted_commit_evidence(committed):
    result = failed_save(committed=committed)
    state, decision = decide(result)
    assert state.phase == "blocked"
    assert decision["status"] == "failed"
    assert decision["error_code"] == "agent.project_workflow.save_failed"
    output = decision["output"]
    assert output["canonical_committed"] is committed
    assert output["saved_project_path"] == ("[REDACTED_ABSOLUTE_PATH:canonical.json]" if committed else "")
    assert output["save_diagnostics"]["stage"] == "export_validation"
    assert "Validator rejected output" in output["save_diagnostics"]["message"]
    assert SECRET not in json.dumps(state.snapshot())
    assert "unrelated_owner_token" not in output
    assert "saved_receipt" not in output
    assert result.output_payload["save_diagnostics"]["access_token"] == SECRET


def test_failed_owner_save_retains_reason_without_granting_save_success():
    result = ActionResult.failed(kind="project.save_current", competence="project_data",
        code="agent.project_workflow.save_failed", message="Required export failed",
        details={"canonical_committed": True, "saved_project_path": "project/canonical.json",
                 "reason": f"required export unavailable; token={SECRET}"})
    state, decision = decide(result)
    assert state.phase == "blocked" and decision["status"] == "failed"
    assert decision["output"]["canonical_committed"] is True
    assert "required export unavailable" in decision["output"]["reason"]
    assert SECRET not in json.dumps(state.snapshot())


def test_failed_save_action_history_preserves_existing_redacted_receipt(tmp_path):
    path = tmp_path / "actions.jsonl"
    store = AgentHistoryStore(history_path=path, mirror_project_history=False, auto_save_turn_docs=False)
    store.append_action(phase="apply", request=ActionRequest(kind="project.save_current"), result=failed_save())
    text = path.read_text(encoding="utf-8")
    event = json.loads(text.splitlines()[-1])
    assert event["status"] == "failed"
    assert event["output_payload"]["canonical_committed"] is True
    assert event["output_payload"]["save_diagnostics"]["stage"] == "export_validation"
    assert SECRET not in text


def test_failed_save_tool_result_reaches_mcp_redacted_without_losing_details(commands, monkeypatch):
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    inspected = session.invoke("canvas.inspect_objects", {})
    revision = inspected.payload["output"]["revision"]
    assert session.invoke("agent.use_competence", {"competence": "project_data"}).payload["status"] == "applied"
    monkeypatch.setattr(commands.runtime, "preview_action", lambda _request: failed_save())
    service = AgentApplicationToolService(session, policy=RedactionPolicy())
    wire = service.call_content("project.save_current", {"name": "project", "expected_revision": revision})
    payload = json.loads(wire.content[0]["text"])
    assert payload["status"] == "failed"
    assert payload["error_code"] == "agent.project_workflow.save_failed"
    assert payload["output"]["canonical_committed"] is True
    assert payload["output"]["save_diagnostics"]["stage"] == "export_validation"
    assert SECRET not in json.dumps(payload)
    assert not service.proposals
