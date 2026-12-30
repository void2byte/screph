"""Canonical Save survives unavailable optional publication without Code authority."""

import json
from pathlib import Path
from types import SimpleNamespace

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.history import AgentHistoryStore
from ai_agent.adapters.project_workflow import project_workflow_specs
from tests.test_ai_agent_project_workflow import _fixture


def test_saved_project_survives_receipt_capacity_failure_and_preserves_warning(tmp_path, monkeypatch):
    from tests.test_agent_handoff_v2 import _canonical_payload

    root, canvas, adapter, context = _fixture(tmp_path)
    save_spec, handoff_spec, _ = project_workflow_specs()
    args = {"name": "sample", "expected_revision": "a" * 64}
    calls = []
    canonical = _canonical_payload()

    def save(_handler, **kwargs):
        calls.append(kwargs)
        path = Path(kwargs["destination"][2])
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(canonical), encoding="utf-8")
        (path.parent.parent / "AGENT_INSTRUCTIONS.md").write_text("Project instructions", encoding="utf-8")
        canvas.current_project_file_path = str(path)
        return True

    monkeypatch.setattr("screen_selector.selector.application.project_save_flow_service.save_with_current_profile", save)
    monkeypatch.setattr("ai_agent.adapters.project_workflow._ISSUED_RECEIPT_LIMIT", 0)
    preview = adapter.preview(ActionRequest(kind=save_spec.kind, input_payload=args, context=context), save_spec)
    request = ActionRequest(kind=save_spec.kind, input_payload=args, context=context,
                            preview_token=preview.preview_token)
    result = adapter.apply(request, save_spec)
    assert len(calls) == 1
    assert result.status is ActionStatus.APPLIED
    assert not result.error_code
    assert result.output_payload["canonical_committed"] is True
    assert result.output_payload["handoff_available"] is False
    assert result.output_payload["saved_project_path"] == canvas.current_project_file_path
    assert json.loads(Path(canvas.current_project_file_path).read_text("utf-8")) == canonical
    warning = result.output_payload["warning"]
    assert warning["code"] == "agent.project_workflow.saved_receipt_unavailable"
    assert "saved_receipt_capacity_exhausted" in warning["reason"]
    assert "saved_receipt" not in result.output_payload
    assert not adapter._issued_receipts

    handoff = adapter.preview(ActionRequest(kind=handoff_spec.kind, context=context,
        input_payload={"saved_receipt": result.output_payload, "objective": "Use the saved project",
                       "expected_revision": "a" * 64}), handoff_spec)
    assert handoff.status is ActionStatus.BLOCKED
    assert adapter.apply(request, save_spec).status is ActionStatus.BLOCKED
    assert len(calls) == 1

    state = AgentTaskState()
    state.begin(AgentChatRequest("task", "session", "Save the project"), {})
    state.phase = "awaiting_confirmation"
    state.pending_action_ids.add(request.request_id)
    assert state.decide(request.request_id, decision="approved", result=result)
    assert state.phase == "ready_to_resume"
    summary = state.snapshot()["decisions"][0]["output"]
    assert summary["canonical_committed"] is True
    assert summary["handoff_available"] is False
    assert summary["warning"] == warning
    assert "saved_receipt" not in summary
    assert summary["saved_project_path"] == canvas.current_project_file_path

    history = tmp_path / "actions.jsonl"
    store = AgentHistoryStore(history_path=history, mirror_project_history=False, auto_save_turn_docs=False)
    store.append_action(phase="apply", request=request, result=result)
    event = json.loads(history.read_text("utf-8").splitlines()[-1])
    assert event["status"] == "applied"
    assert event["output_payload"]["warning"] == warning
    assert event["output_payload"]["handoff_available"] is False
    assert event["output_payload"]["saved_project_path"] == canvas.current_project_file_path


def test_default_save_issues_canonical_receipt_without_publishing_generation(tmp_path, monkeypatch):
    from tests.test_agent_handoff_v2 import _canonical_payload
    from ide_interaction.agent_handoff_v2.snapshot import publisher
    _, canvas, adapter, context = _fixture(tmp_path)
    spec = project_workflow_specs()[0]
    args = {"name": "sample", "expected_revision": "a" * 64}

    def save(_handler, **kwargs):
        path = Path(kwargs["destination"][2])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_canonical_payload()), encoding="utf-8")
        canvas.current_project_file_path = str(path)
        return True

    def forbidden(*args, **kwargs):
        raise AssertionError("Save must not prepare a generation in originals mode")

    monkeypatch.setattr("screen_selector.selector.application.project_save_flow_service.save_with_current_profile", save)
    monkeypatch.setattr(publisher, "ensure_current_generation", forbidden)
    for _ in range(2):
        preview = adapter.preview(ActionRequest(kind=spec.kind, input_payload=args, context=context), spec)
        result = adapter.apply(ActionRequest(kind=spec.kind, input_payload=args, context=context,
                               preview_token=preview.preview_token), spec)
        assert result.status is ActionStatus.APPLIED
        assert result.output_payload["handoff_prepared"] is False
        assert set(result.output_payload["saved_receipt"]) == {
            "receipt_id", "canonical_path", "project_id", "canonical_sha256"}
    assert not list(tmp_path.rglob("agent_handoff_v2"))
