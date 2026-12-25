"""External execution forwards the owner-issued catalog and task admission."""

from unittest.mock import Mock

import pytest

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent.contracts import ActionSpec, AgentContextSnapshot
from ai_agent.external.session import ExternalAgentSession, external_catalog
from ai_agent.tools.mcp_server import _agent_tool_catalog
from tests.test_ai_agent_roi_chat import host


def test_external_mcp_keeps_all_embedded_transport_schemas():
    external = {spec.name: spec for spec in external_catalog()}
    for spec in _agent_tool_catalog():
        assert external[spec.name] == spec
    assert set(external) == {spec.name for spec in _agent_tool_catalog()} | {
        "screph_context", "screph_status", "screph_finish"}


@pytest.mark.parametrize("competence", ["application", "model_training"])
def test_external_catalog_is_exact_runtime_session_catalog(tmp_path, monkeypatch, qtbot, competence):
    from tests.test_agent_application_tools import runtime_for

    runtime = runtime_for(tmp_path)
    # A newly registered owner tool must flow through without an external allowlist.
    runtime.action_router.registry.register(ActionSpec(
        kind="application.parity_probe", competence="application", adapter_key="application_surfaces",
        title="Owner catalog parity probe", input_schema={"type": "object", "properties": {
            "owner_revision": {"type": "string", "minLength": 64}}, "additionalProperties": False}))
    context = AgentContextSnapshot("settings", competence=competence, session_id="external-parity")
    request = AgentChatRequest("turn", context.session_id, "Inspect the application", invocation_context={
        "competence": competence})
    factory = Mock(wraps=runtime.create_tool_session)
    monkeypatch.setattr(runtime, "create_tool_session", factory)
    external = ExternalAgentSession(runtime, status_provider=lambda: {})
    try:
        external.begin_turn(request, context)
        factory.assert_called_once_with(request, context)
        owner = external.dispatcher.session if external.dispatcher else None
        expected = list(owner.catalog) if owner is not None else []
        assert external.call("screph_catalog", {})["tools"] == expected
        if competence == "model_training":
            assert expected == []  # AC-1 has no mutation or training authority.
        else:
            assert isinstance(owner, AgentToolSession)
            assert "application.parity_probe" in {row["name"] for row in expected}
            external.call("screph_call", {"name": "agent.use_competence", "arguments": {
                "competence": "settings_dependencies"}})
            assert external.call("screph_catalog", {})["tools"] == list(owner.catalog)
    finally:
        external.cancel()
        qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())


def test_external_roi_runs_prepare_hook_and_uses_runtime_factory(host, monkeypatch, qtbot, tmp_path):
    from ai_agent import history
    from llm.ui.role_model_selector import RoleLlmModelSelector
    from tests.test_ai_agent_roi_chat import Target

    monkeypatch.setattr(history, "default_history_path", lambda: tmp_path / "agent-history.jsonl")
    monkeypatch.setattr(RoleLlmModelSelector, "_available_rows", lambda *_, **__: [])
    _parent, _settings, opener = host
    target = Target()
    window = opener(target)
    window.runtime.settings_manager.set_setting("ai_agent.agent.execution_surface", "codex_desktop")
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    factory = Mock(wraps=window.runtime.create_tool_session)
    monkeypatch.setattr(window.runtime, "create_tool_session", factory)
    # Exercise the real workspace and external admission without opening Desktop.
    monkeypatch.setattr(ExternalAgentSession, "open", lambda self, root: None)
    window.views.task_edit.setPlainText("Inspect the original ROI")
    window.submit_task_text(window.views.task_edit.toPlainText(), input_channel="external")
    external = window._chat_execution.external
    try:
        assert external is not None
        assert target.jobs and window.runtime.roi_adapter.request_id
        assert window.runtime.roi_auto_apply_consent is not None
        assert external.request.metadata["roi_chat"] is True
        factory.assert_called_once_with(external.request, window.context)
        assert isinstance(external.dispatcher.session, AgentToolSession)
        tools = external.call("screph_catalog", {})["tools"]
        assert tools == list(external.dispatcher.session.catalog)
        assert {row["name"] for row in tools} == {
            "cv.roi.describe", "cv.roi.propose", "cv.roi.status", "cv.roi.cancel",
            "agent.request_user_input", "agent.use_competence"}
        discovery = next(row for row in tools if row["name"] == "agent.use_competence")
        assert set(discovery["input_schema"]["properties"]["competence"]["enum"]) == {"agent", "cv"}
    finally:
        window.stop_task()
        if external is not None:
            qtbot.waitUntil(lambda: not external._cleanup_thread.is_alive())
