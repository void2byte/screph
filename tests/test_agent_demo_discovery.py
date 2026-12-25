"""Progressive demo discovery uses the same session boundary in every backend."""

from types import SimpleNamespace

import pytest

from ai_agent.action_registry import AgentActionRegistry
from ai_agent.action_router import AgentActionRouter
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession, ToolCallCancelled
from ai_agent.contracts import ActionResult, ActionStatus, AgentContextSnapshot
from ai_agent.permissions import AgentPolicy
from ai_agent.tools.service import AgentApplicationToolService


def make_session(monkeypatch, *, allowed=None):
    from ai_agent.adapters.demonstrations import demonstration_specs
    import utils.qt_threading

    monkeypatch.setattr(utils.qt_threading, "require_qt_gui_thread", lambda *args: True)
    registry = AgentActionRegistry()
    for spec in demonstration_specs():
        registry.register(spec)
    calls = []

    def apply(request, spec):
        calls.append(request.kind)
        return ActionResult(status=ActionStatus.APPLIED, kind=request.kind,
                            competence=spec.competence, output_payload={"started": True})

    router = AgentActionRouter(registry=registry, adapters={"demonstrations": SimpleNamespace(apply=apply)})
    settings = SimpleNamespace(enabled=True, workspace_enabled=True, policy=AgentPolicy())
    access = SimpleNamespace(load=lambda: settings, load_policy=lambda: settings.policy,
                             competence_enabled=lambda name: True)
    runtime = SimpleNamespace(action_router=router, settings_access=access,
                              settings_manager=settings, _attachments={},
                              apply_action=router.apply,
                              preview_action=lambda request: pytest.fail("Demo must not request review"))
    invocation = {} if allowed is None else {
        "allowed_actions": allowed, "policy_gates": {"enforce_allowed_actions": True}}
    request = AgentChatRequest("r", "s", "Запусти ознакомительную демонстрацию", invocation_context=invocation)
    return AgentToolSession(runtime, request, AgentContextSnapshot(source="agent")), calls, settings


def test_progressive_catalog_and_immediate_launch(monkeypatch):
    session, calls, _ = make_session(monkeypatch)
    service = AgentApplicationToolService(session, policy=None)
    assert [t["name"] for t in service.catalog] == ["agent.use_competence"]
    assert "Demonstrations" in service.catalog[0]["description"]
    assert "demo.program-overview" not in str(service.catalog)
    blocked = service.invoke("demonstrations.launch", {"scenario_id": "demo.program-overview"})
    assert blocked.payload["status"] == "blocked"
    assert blocked.payload["error_code"] == "agent.tool_not_allowed"
    assert not blocked.proposed_actions and calls == []
    discovered = service.invoke("agent.use_competence", {"competence": "demonstrations"})
    assert "click" in discovered.payload["output"]["guidance"]
    assert calls == []
    launch = next(t for t in service.catalog if t["name"] == "demonstrations.launch")
    assert launch["execution"] == "execute_on_user_request"
    result = service.invoke("demonstrations.launch", {"scenario_id": "demo.program-overview"})
    assert result.payload["status"] == "applied"
    assert not result.proposed_actions
    assert calls == ["demonstrations.launch"]


def test_allowlist_and_disable_are_not_bypassed(monkeypatch):
    session, calls, settings = make_session(monkeypatch, allowed=["demonstrations.list"])
    session.invoke("agent.use_competence", {"competence": "demonstrations"})
    assert session.invoke("demonstrations.launch", {"scenario_id": "demo.program-overview"}).payload["status"] == "blocked"
    settings.enabled = False
    assert session.invoke("demonstrations.list", {}).payload["status"] == "blocked"
    assert calls == []
    session.cancel()
    with pytest.raises(ToolCallCancelled):
        session.invoke("demonstrations.list", {})


def test_empty_allowlist_does_not_advertise_demos(monkeypatch):
    session, calls, _ = make_session(monkeypatch, allowed=[])
    assert session.catalog == ()
    assert session.invoke("agent.use_competence", {"competence": "demonstrations"}).payload["status"] == "blocked"
    assert not calls


def test_default_wiring_and_live_competence_setting():
    from ai_agent.action_registry import build_default_action_registry
    from ai_agent.adapters import build_default_adapters
    from ai_agent.settings_access import AIAgentSettingsAccess
    from ai_agent.settings_schema import iter_ai_agent_specs
    from ai_agent.settings_view_model import AIAgentSettingsViewModel
    from tests.settings_test_double import MutableSettingsTestDouble

    class Settings(MutableSettingsTestDouble):
        def __init__(self):
            self.values = {}

        def get_setting(self, key, default=None, expected_type=None):
            return self.values.get(key, default)

    settings = Settings()
    adapters = build_default_adapters(settings_manager=settings)
    spec = build_default_action_registry().get("demonstrations.launch")
    assert spec.adapter_key in adapters
    assert spec.input_schema["additionalProperties"] is False
    key = "ai_agent.competencies.demonstrations.enabled"
    assert any(item.key == key for item in iter_ai_agent_specs())
    access = AIAgentSettingsAccess(settings)
    assert access.competence_enabled("demonstrations")
    settings.values[key] = False
    assert not access.competence_enabled("demonstrations")
    saved = AIAgentSettingsViewModel.load(settings).to_settings_dict()
    assert saved["ai_agent"]["competencies"]["demonstrations"]["enabled"] is False
