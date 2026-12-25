from __future__ import annotations

import ai_agent.codegen_requests as codegen_requests
import ai_agent.runtime as agent_runtime_module
from ai_agent.action_registry import AgentActionRegistry
from ai_agent.contracts import (
    ActionRequest,
    ActionResult,
    ActionRiskLevel,
    ActionSpec,
    ActionStatus,
)
from ai_agent.event_normalizer import normalize_event
from ai_agent.permissions import AgentPolicy
from ai_agent.runtime import AIAgentRuntime
from tests.settings_test_double import MutableSettingsTestDouble


class _Settings(MutableSettingsTestDouble):
    def __init__(self):
        self.values = {
            "ai_agent.enabled": True,
            "ai_agent.activation_mode": "button_only",
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


def _action_request_payload() -> dict:
    return {
        "request_id": "request_action",
        "session_id": "session_1",
        "conversation_id": "conversation_1",
        "target": "screph",
        "kind": "action",
        "title": "List Codegen sessions",
        "prompt": "Show the currently active sessions.",
        "action_kind": "codegen.list_sessions",
        "payload": {},
        "requires_confirmation": True,
        "created_at": "2026-08-20T10:00:00+00:00",
    }


def test_codegen_action_request_hint_preserves_router_confirmation_marker():
    spec = ActionSpec(
        kind="codegen.list_sessions",
        competence="codegen",
        title="List sessions",
        adapter_key="codegen",
        risk_level=ActionRiskLevel.READ_ONLY,
        can_apply_directly=True,
    )
    registry = AgentActionRegistry()
    registry.register(spec)
    event = normalize_event(
        codegen_requests.CODEGEN_ACTION_REQUEST_EVENT,
        "codegen.agent",
        {"request": _action_request_payload()},
        event_id="request_action",
    )

    response = codegen_requests.build_codegen_request_hint_response(
        event,
        registry=registry,
        policy=AgentPolicy(),
    )

    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    marker = action.input_payload[codegen_requests.CODEGEN_ACTION_REQUEST_MARKER]
    assert action.kind == "codegen.list_sessions"
    assert action.permission_required is True
    assert action.can_apply_directly is False
    assert marker["request_id"] == "request_action"
    assert marker["action_kind"] == "codegen.list_sessions"


def test_codegen_consultation_resolution_returns_agent_answer(monkeypatch):
    calls = []
    monkeypatch.setattr(
        codegen_requests,
        "resolve_codegen_action_request",
        lambda **kwargs: calls.append(kwargs) or {"status": "resolved"},
    )
    request = {
        **_action_request_payload(),
        "request_id": "request_consultation",
        "target": "ai_agent",
        "kind": "consultation",
        "action_kind": "",
    }
    context = {
        "metadata": {
            "agent_event": {
                "kind": codegen_requests.CODEGEN_ACTION_REQUEST_EVENT,
                "payload": {"request": request},
            }
        }
    }

    result = codegen_requests.resolve_codegen_consultation(
        context,
        answer="Use the preview path.",
    )

    assert result == {"status": "resolved"}
    assert calls == [
        {
            "session_id": "session_1",
            "request_id": "request_consultation",
            "status": "resolved",
            "responder": "ai_agent",
            "action_kind": "",
            "message": "Use the preview path.",
            "payload": {},
        }
    ]


def test_codegen_action_result_is_delivered_only_after_terminal_apply(monkeypatch):
    calls = []
    monkeypatch.setattr(
        codegen_requests,
        "resolve_codegen_action_request",
        lambda **kwargs: calls.append(kwargs) or {"status": "resolved"},
    )
    marker = {
        "request_id": "request_action",
        "session_id": "session_1",
        "conversation_id": "conversation_1",
        "target": "screph",
        "action_kind": "codegen.list_sessions",
    }
    request = ActionRequest(
        kind="codegen.list_sessions",
        input_payload={codegen_requests.CODEGEN_ACTION_REQUEST_MARKER: marker},
    )

    assert codegen_requests.resolve_codegen_action_result(
        request,
        ActionResult(
            status=ActionStatus.PREVIEW,
            kind=request.kind,
            competence="codegen",
        ),
    ) is None
    assert calls == []

    codegen_requests.resolve_codegen_action_result(
        request,
        ActionResult(
            status=ActionStatus.APPLIED,
            kind=request.kind,
            competence="codegen",
            message="Sessions listed.",
            output_payload={"session_count": 2},
        ),
    )

    assert calls[0]["status"] == "resolved"
    assert calls[0]["responder"] == "screph"
    assert calls[0]["payload"]["action_result"]["status"] == "applied"


def test_runtime_syncs_codegen_consultation_into_hint_inbox(monkeypatch):
    request = {
        **_action_request_payload(),
        "request_id": "request_consultation",
        "target": "ai_agent",
        "kind": "consultation",
        "action_kind": "",
        "title": "Check architecture",
    }
    pending = [request]
    monkeypatch.setattr(
        agent_runtime_module,
        "load_pending_codegen_requests",
        lambda **_kwargs: tuple(pending),
    )
    runtime = AIAgentRuntime(settings_manager=_Settings())

    assert runtime.sync_codegen_action_requests(force=True) == 1
    hints = runtime.pending_hints()
    assert len(hints) == 1
    assert hints[0].event_id == "request_consultation"
    assert "Check architecture" in hints[0].response.answer

    pending.clear()
    assert runtime.sync_codegen_action_requests(force=True) == 0
    assert runtime.pending_hints() == ()
