"""Host coding scope stays live, task-bound and revocable across MCP review."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_agent.adapters.project_workflow import ProjectWorkflowAgentAdapter, project_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ide_interaction.agent_handoff_v2.coding_scope import CodingScope
from tests.test_ai_agent_codegen_routes import _FakeSettingsManager
from tests.test_ai_agent_project_workflow import _fixture, _issued_receipt
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, drain


def _scope(root):
    return CodingScope.from_payload({"workspace": str(root),
        "primary_file": "package/runtime.py", "write_allow_patterns": ["package/**", "tests/**"]},
        authority_root=root)


def test_scope_is_not_restored_from_history_or_shared_across_sessions(tmp_path):
    root, canvas, adapter, context = _fixture(tmp_path)
    scope = _scope(root)
    token = adapter.bind_coding_scope(session_id="live-session", output_root=root, scope=scope)
    context = replace(context, session_id="live-session",
                      metadata={**context.metadata, "coding_scope_lease": token})
    request = ActionRequest(kind="project.handoff_to_code", context=context)
    assert adapter._coding_scope(request, root) is scope
    with pytest.raises(ValueError, match="lease_expired_or_changed"):
        adapter._coding_scope(replace(request, context=replace(context, session_id="other-session")), root)
    restored = ProjectWorkflowAgentAdapter(canvas, element_commands=adapter.element_commands)
    with pytest.raises(ValueError, match="lease_expired_or_changed"):
        restored._coding_scope(request, root)
    adapter.revoke_coding_scope(token)
    with pytest.raises(ValueError, match="lease_expired_or_changed"):
        adapter._coding_scope(request, root)


def test_explicit_scope_forwards_exact_existing_workspace_and_revokes_before_apply(tmp_path, monkeypatch):
    from screen_selector.selector.application import code_tool_service
    from screen_selector.selector.application.code_tool_service import CodeToolDispatchResult
    root, canvas, adapter, context = _fixture(tmp_path)
    project = root / "saved" / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    receipt = _issued_receipt(adapter, canvas, project, root)
    scope = _scope(root)
    token = adapter.bind_coding_scope(session_id="session", output_root=root, scope=scope)
    context = replace(context, session_id="session", metadata={**context.metadata, "coding_scope_lease": token})
    # An unanswered file policy choice is a modal dialog: the test would never return.
    settings = _FakeSettingsManager({"agent_handoff.ask_project_file_policy": False})
    monkeypatch.setattr(code_tool_service, "_resolve_backend",
                        lambda _: SimpleNamespace(mode="codex_cli", settings_manager=settings))
    monkeypatch.setattr("runtime.agent_hosts.codex.settings.use_desktop_ui", lambda _: False)
    calls = []
    def send(*args, **kwargs):
        calls.append(kwargs)
        return CodeToolDispatchResult(status="starting", code="preparing")
    monkeypatch.setattr(code_tool_service, "send_code_context", send)
    spec = project_workflow_specs()[1]
    request = ActionRequest(kind=spec.kind, context=context, input_payload={
        "saved_receipt": receipt, "objective": "Update the existing package", "expected_revision": "a" * 64})
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["code_scope"] == scope.to_payload()
    applied = adapter.apply(replace(request, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED
    assert calls[0]["workspace_dir"] == str(root)
    assert calls[0]["coding_scope"] is scope
    assert calls[0]["project_file_policy"] == {"copy_categories": []}
    another = adapter.preview(request, spec)
    adapter.revoke_coding_scope(token)
    blocked = adapter.apply(replace(request, preview_token=another.preview_token), spec)
    assert blocked.status is ActionStatus.BLOCKED and len(calls) == 1


@pytest.mark.parametrize("terminal", ["stop", "completed"])
def test_controlled_task_consumes_scope_once_and_terminal_revokes_it(commands, tmp_path, qtbot, terminal):
    from ai_agent.chat import AgentWorkspaceStore, AgentWorkspaceStateStore
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    workflow = commands.runtime.action_router.adapters["project_workflow"]
    root = tmp_path / "existing-package"
    root.mkdir()
    scope = _scope(root)
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "state.json"))
    qtbot.addWidget(window)
    session = None
    try:
        window.start_controlled_task("Inspect the existing package", execution="external", mode="delegated",
                                    artifact_consent=False, output_root=str(root), code_scope=scope)
        session = window._chat_execution.external
        assert session is not None
        token = window.context.metadata["coding_scope_lease"]
        assert workflow._coding_scopes[token][2] is scope
        assert window._controlled_coding_scope is None
        if terminal == "completed":
            window._task_state.phase = "completed"
            window._on_chat_worker_finished(window._task_state.request.request_id)
        else:
            window.cancel_controlled_task()
        assert token not in workflow._coding_scopes
    finally:
        window.cancel_controlled_task()
        if session is not None:
            drain(qtbot, session)
        window.close()
