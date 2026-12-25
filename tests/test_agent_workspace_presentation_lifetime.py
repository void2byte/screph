"""Real workspace regressions for draft review, origin leases and settings reuse."""

from dataclasses import replace
from uuid import uuid4

import pytest

from ai_agent import AIAgentRuntime
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.history import AgentHistoryStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from ui_common.workspace_owners import workspace_owner_registry
from tests.test_ai_agent_element_commands import commands
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager
from tests.test_agent_external_session import isolated_external_environment, drain
from tests.test_agent_workspace_presentation import _owner


def _window(commands, qtbot, tmp_path, name):
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    window = AgentWorkspaceWindow(runtime=commands.runtime,
        context=replace(commands.context, competence="application"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / name, mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / (name + ".json")))
    qtbot.addWidget(window)
    window.show()
    return window


def _prepare(window, kind, workspace_ref, **arguments):
    router = window.runtime.action_router
    adapter = router.adapters["workspace_presentation"]
    inspected = adapter.apply(ActionRequest("workspace.inspect", {"workspace_ref": workspace_ref},
        context=window.context), router.registry.get("workspace.inspect"))
    assert inspected.status is ActionStatus.APPLIED, inspected
    action = ActionRequest(kind, {"workspace_ref": workspace_ref,
        "expected_revision": inspected.output_payload["revision"], **arguments},
        context=window.context, request_id=uuid4().hex)
    spec = router.registry.get(kind)
    preview = adapter.preview(action, spec)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    return adapter, spec, replace(action, confirmed=True, preview_token=preview.preview_token)


@pytest.mark.parametrize("change", ["text", "text_aba", "context", "conversation", "busy"])
def test_clear_draft_review_cannot_clear_a_changed_owner_state(commands, qtbot, tmp_path, change):
    window = _window(commands, qtbot, tmp_path, "clear-" + change)
    window.views.task_edit.setPlainText("Draft A")
    adapter, spec, action = _prepare(window, "workspace.invoke_action",
        window.workspace_plugin_host.workspace_ref, action_id="agent.clear_draft")
    session = None
    try:
        if change == "text":
            # Same length, so a chars-only fingerprint cannot satisfy this test.
            window.views.task_edit.setPlainText("Draft B")
        elif change == "text_aba":
            window.views.task_edit.setPlainText("Draft B")
            window.views.task_edit.setPlainText("Draft A")
        elif change == "context":
            window.set_invocation_context(replace(window.context, subject_id="another-subject"))
        elif change == "conversation":
            window.conversations.new("custom")
            window.views.task_edit.setPlainText("Fresh conversation draft")
        else:
            from ai_agent.external.session import ExternalAgentSession

            # A real turn-scoped owner makes the workspace busy without opening
            # a client, starting a model or creating a worker process.
            session = ExternalAgentSession(window.runtime, status_provider=lambda: {"phase": "running"}, parent=window)
            session.begin_turn(commands.request, window.context)
            window._chat_execution.external = session
            assert window.is_chat_busy()
        before = window.views.task_edit.toPlainText()
        result = adapter.apply(action, spec)
        assert result.status is ActionStatus.BLOCKED, result
        assert window.views.task_edit.toPlainText() == before
        assert adapter.apply(action, spec).status is ActionStatus.BLOCKED
    finally:
        if session is not None:
            window._chat_execution.external = None
            drain(qtbot, session)
        window.close()


def test_fresh_clear_draft_review_dispatches_only_to_the_selected_owner(commands, qtbot, tmp_path):
    window = _window(commands, qtbot, tmp_path, "clear-current")
    window.views.task_edit.setPlainText("Reviewed draft")
    sent = []
    window.task_submitted.connect(sent.append)
    try:
        adapter, spec, action = _prepare(window, "workspace.invoke_action",
            window.workspace_plugin_host.workspace_ref, action_id="agent.clear_draft")
        assert window.views.task_edit.toPlainText() == "Reviewed draft"
        result = adapter.apply(action, spec)
        assert result.status is ActionStatus.APPLIED, result
        assert window.views.task_edit.toPlainText() == ""
        assert result.output_payload["invoked"] and result.output_payload["task_submitted"] is False
        assert result.output_payload["domain_execution_verified"] is False
        assert sent == []
    finally:
        window.close()


@pytest.mark.parametrize("second_overlay", [False, True])
def test_closing_shared_runtime_window_releases_only_its_presentation_origin(commands, qtbot, tmp_path, second_overlay):
    root, child, surface, host, _, _ = _owner(qtbot, commands.settings)
    first = _window(commands, qtbot, tmp_path, "first-origin")
    second = _window(commands, qtbot, tmp_path, "second-origin")
    assert first.runtime is second.runtime
    assert first.context.metadata["agent_workspace_origin"] != second.context.metadata["agent_workspace_origin"]
    try:
        adapter, spec, action = _prepare(first, "workspace.set_surface", host.workspace_ref,
            surface_id="fixture.panel", visible=False, title="First workspace title")
        assert adapter.apply(action, spec).status is ActionStatus.APPLIED
        assert child.title() == "First workspace title" and not surface.visible()
        if second_overlay:
            adapter, spec, action = _prepare(second, "workspace.set_surface", host.workspace_ref,
                surface_id="fixture.panel", visible=True, title="Second workspace title")
            assert adapter.apply(action, spec).status is ActionStatus.APPLIED
            assert child.title() == "Second workspace title" and not surface.visible()
        second.close()
        qtbot.waitUntil(lambda: second.workspace_plugin_host.closed)
        assert child.title() == "First workspace title" and not surface.visible()
        assert first.isVisible()
        first.close()
        qtbot.waitUntil(lambda: first.workspace_plugin_host.closed)
        assert child.title() == "Owner title" and surface.visible()
    finally:
        second.close()
        first.close()
        host.shutdown()


def test_cached_workspace_with_another_settings_runtime_is_a_new_owner(commands, qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from ai_agent.ui import workspace as workspace_module

    created = []

    class IsolatedWorkspace(AgentWorkspaceWindow):
        """Use the real window and opener with only local persistence injected."""

        def __init__(self, **kwargs):
            identity = str(len(created))
            kwargs["store"] = AgentWorkspaceStore(sessions_root=tmp_path / ("reuse-" + identity), mirror_project_history=False)
            kwargs["state_store"] = AgentWorkspaceStateStore(path=tmp_path / ("reuse-" + identity + ".json"))
            super().__init__(**kwargs)
            created.append(self)

    monkeypatch.setattr(workspace_module, "AgentWorkspaceWindow", IsolatedWorkspace)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    other_settings = _FakeSettingsManager({"ai_agent.agent.default_backend": "custom"})
    other_runtime = AIAgentRuntime(settings_manager=other_settings,
        history_store=AgentHistoryStore(history_path=tmp_path / "other-history.jsonl", mirror_project_history=False))
    parent = QWidget()
    qtbot.addWidget(parent)
    first = workspace_module.open_agent_workspace(parent, runtime=commands.runtime,
        context=commands.context, initial_task="Preserve this original draft")
    qtbot.addWidget(first)
    first_context, first_store = first.context, first.store
    first_ref = first.workspace_plugin_host.workspace_ref
    second = workspace_module.open_agent_workspace(parent, runtime=other_runtime,
        context=commands.context, initial_task="A separate unsent draft")
    qtbot.addWidget(second)
    try:
        assert second is not first and parent.ai_agent_workspace is second
        assert first.runtime is commands.runtime and first._chat_execution.runtime is commands.runtime
        assert first._agent_settings_manager() is commands.settings
        assert first.context is first_context and first.store is first_store
        assert first.views.task_edit.toPlainText() == "Preserve this original draft"
        assert second.runtime is other_runtime and second._chat_execution.runtime is other_runtime
        assert second._agent_settings_manager() is other_settings
        assert second.views.task_edit.toPlainText() == "A separate unsent draft"
        assert first.isVisible() and second.isVisible()
        registry = workspace_owner_registry()
        second_ref = second.workspace_plugin_host.workspace_ref
        assert registry.resolve(first_ref, commands.settings).owner() is first
        assert registry.resolve(second_ref, other_settings).owner() is second
        with pytest.raises(ValueError):
            registry.resolve(first_ref, other_settings)
        with pytest.raises(ValueError):
            registry.resolve(second_ref, commands.settings)
        again = workspace_module.open_agent_workspace(parent, runtime=other_runtime, context=commands.context)
        assert again is second and len(created) == 2
        assert first.views.task_edit.toPlainText() == "Preserve this original draft"
        assert second.views.task_edit.toPlainText() == "A separate unsent draft"
    finally:
        second.close()
        first.close()
