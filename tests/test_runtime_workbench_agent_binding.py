"""Explicit Workbench→Agent UI attachment, authority and Qt worker lifetime."""
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from shiboken6 import isValid

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat.workspace_state import AgentWorkspaceState, AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from runtime.workbench import RuntimeCatalogContext, RuntimeTargetCatalog, RunInspectionController, WorkbenchLifecycle
from runtime.workbench.ui import RunInspectionWindow
from tests.test_runtime_workbench_foundation import _Provider
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager
from tests.test_agent_external_session import isolated_external_environment


def _window(qtbot, *, settings=None, attached=True, register=True):
    class Provider(_Provider):
        def descriptors(self, context):
            return tuple(replace(row, configuration_schema={"type": "object", "properties": {
                "subject_id": {"type": "string"}}}) for row in super().descriptors(context))
    provider = Provider()
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)), RuntimeCatalogContext(
        program_mode="general", project_id="controlled-project", project_revision="controlled-revision",
        target_configurations={"tests.target": {"subject_id": "ready"}}))
    if attached:
        controller.open_selected(configuration={"subject_id": "ready"})
    window = RunInspectionWindow(controller, settings_manager=settings)
    if register:
        qtbot.addWidget(window)
    window.show()
    return window, controller, provider


def _settings():
    return _FakeSettingsManager({"ai_agent.enabled": True})


def _open(window, qtbot):
    qtbot.mouseClick(window.agent_button, Qt.MouseButton.LeftButton)
    workspace = getattr(window, "ai_agent_workspace", None)
    assert workspace is not None
    return workspace


def _close(window, controller, qtbot):
    if isValid(window):
        window.close()
    qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CLOSED)


def test_runtime_agent_button_requires_explicit_settings_and_live_session(qtbot):
    without, owner, _provider = _window(qtbot)
    assert not without.agent_button.isEnabled()
    assert without.agent_button.objectName() == "runtimeWorkbenchOpenAgentButton"
    assert without.agent_button.accessibleName() and without.agent_button.toolTip()
    without.retranslate_ui()
    assert without.agent_button.text() == "Открыть в Агенте"
    _close(without, owner, qtbot)
    window, controller, _provider = _window(qtbot, settings=_settings(), attached=False)
    assert not window.agent_button.isEnabled()
    controller.open_selected(configuration={"subject_id": "ready"})
    qtbot.waitUntil(window.agent_button.isEnabled)
    _close(window, controller, qtbot)


def test_runtime_agent_real_workspace_has_only_explicit_owner_and_stop_preserves_runtime(qtbot):
    settings = _settings()
    window, controller, provider = _window(qtbot, settings=settings)
    workspace = _open(window, qtbot)
    runtime = workspace.runtime
    adapter = runtime.action_router.adapters["runtime_workbench"]
    assert runtime.settings_manager is settings
    assert workspace.context.source == "runtime_workbench" and workspace.context.competence == "automation"
    assert workspace.context.metadata.items() >= adapter.context_metadata().items()
    assert workspace.context.metadata["runtime_workbench_project_id"] == "controlled-project"
    result = runtime.apply_action(ActionRequest("runtime.workbench.inspect", {}, context=workspace.context))
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["session"]["session_id"] == controller.state.session.session_id
    assert _open(window, qtbot) is workspace
    workspace.stop_task()
    assert controller.state.lifecycle is WorkbenchLifecycle.ATTACHED
    assert not provider.last_backend.closed
    _close(window, controller, qtbot)


def test_runtime_selection_never_reads_or_overwrites_general_workspace_and_repeat_keeps_draft(qtbot):
    general = AgentWorkspaceStore()
    general.ensure_session({"surface": "workspace", "competence": "automation", "project_path": ""})
    general.append_message(role="user", content="unrelated history")
    selection = AgentWorkspaceStateStore()
    selection.save(AgentWorkspaceState(general.session_id, "timeline"))
    original = selection.path.read_bytes()
    window, controller, _ = _window(qtbot, settings=_settings())
    workspace = _open(window, qtbot)
    conversation = workspace.store.session_id
    assert conversation != general.session_id
    assert workspace.context.session_id == conversation != workspace.context.subject_id
    assert workspace.state_store.path.parent == workspace.store.paths.session_dir
    assert workspace.views.tabs.currentIndex() == 0
    assert not workspace.store.load_messages()
    workspace.conversations.open(general.session_id)
    assert workspace.store.session_id == conversation
    workspace.views.task_edit.setPlainText("draft in progress")
    before = workspace.store.load_context_snapshots()
    assert workspace.close()
    assert _open(window, qtbot) is workspace
    assert workspace.views.task_edit.toPlainText() == "draft in progress"
    assert workspace.store.load_context_snapshots() == before
    assert workspace._task_state.phase == "idle"
    assert {row["session_id"] for row in workspace.conversations.rows()} == {conversation}
    _close(window, controller, qtbot)
    assert selection.path.read_bytes() == original
    assert len(general.load_messages()) == 1


def test_runtime_task_memory_uses_the_actual_context_and_rejects_late_foreign_result(qtbot):
    window, controller, _ = _window(qtbot, settings=_settings())
    workspace = _open(window, qtbot)
    conversation = workspace.store.session_id
    snapshot = workspace._append_context_snapshot(reason="test")
    request = AgentChatRequest("first-task", conversation, "test", context_snapshot=snapshot)
    workspace._task_state.begin(request, {"context_payload": workspace._context_payload()})
    workspace._pending_chat_turns[request.request_id] = {}
    workspace._on_chat_worker_result(AgentChatResult(request.request_id, "another-chat", "completed"))
    assert request.request_id in workspace._pending_chat_turns
    assert workspace._task_state.phase == "running"
    workspace.stop_task()
    memory = workspace.store.load_task_memory()
    assert memory["phase"] == "cancelled" and memory["task_id"] == request.request_id
    assert memory["conversation_id"] == conversation
    assert memory["runtime_session"]["session_id"] == controller.state.session.session_id
    assert memory["runtime_session"]["attachment_generation"] == controller.attachment_generation
    assert controller.state.lifecycle is WorkbenchLifecycle.ATTACHED
    _close(window, controller, qtbot)


def test_manual_continuation_checks_live_port_even_when_stored_ids_still_match(qtbot):
    window, controller, _ = _window(qtbot, settings=_settings())
    workspace = _open(window, qtbot)
    conversation = workspace.store.session_id
    request = AgentChatRequest("first", conversation, "inspect",
                               context_snapshot=workspace._append_context_snapshot(reason="test"))
    request = workspace._delegated_execution.begin(request, mode="manual")
    state = workspace._task_state
    state.begin(request, {"context_payload": workspace._context_payload(),
                          "user_message": {}, "artifact_consent_payload": {}})
    state.observe(AgentChatResult("first", conversation, "awaiting_confirmation",
        proposed_actions=({"action_id": "check"},), diagnostics={"code": "agent.tool_action_prepared"}))
    assert state.decide("check", decision="user_edited")
    workspace.runtime.action_router.adapters["runtime_workbench"].revoke()
    workspace.submit_task_text(request.text, input_channel="continuation")
    assert "runtime.workbench.scope_changed" in workspace.views.status_label.text()
    assert state.request.request_id == "first" and state.phase == "blocked"
    assert workspace.store.load_task_memory()["phase"] == "blocked"
    assert not workspace._pending_chat_turns and not workspace.is_chat_busy()
    assert controller.state.lifecycle is WorkbenchLifecycle.ATTACHED
    _close(window, controller, qtbot)


def test_two_runtime_windows_keep_distinct_agent_owner_contexts(qtbot):
    one, first, _provider = _window(qtbot, settings=_settings())
    two, second, _provider2 = _window(qtbot, settings=_settings())
    first_ui, second_ui = _open(one, qtbot), _open(two, qtbot)
    assert first_ui.runtime is not second_ui.runtime
    assert first_ui.store.session_id != second_ui.store.session_id
    assert first_ui.state_store.path != second_ui.state_store.path
    second_conversation = second_ui.store.session_id
    second_ui.conversations.open(first_ui.store.session_id)
    assert second_ui.store.session_id == second_conversation
    first_adapter = first_ui.runtime.action_router.adapters["runtime_workbench"]
    second_adapter = second_ui.runtime.action_router.adapters["runtime_workbench"]
    assert first_adapter.context_metadata()["runtime_workbench_owner_id"] != second_adapter.context_metadata()["runtime_workbench_owner_id"]
    with pytest.raises(ValueError, match="context_mismatch"):
        first_adapter.require_task_context(second_ui.context)
    _close(one, first, qtbot)
    second_adapter.require_task_context(second_ui.context)
    assert second.state.lifecycle is WorkbenchLifecycle.ATTACHED
    _close(two, second, qtbot)


def test_runtime_session_reopen_with_same_ids_revokes_old_agent_before_new_explicit_open(qtbot, monkeypatch):
    from ai_agent.conversations import coordination_execution
    window, controller, _provider = _window(qtbot, settings=_settings())
    workspace = _open(window, qtbot)
    adapter = workspace.runtime.action_router.adapters["runtime_workbench"]
    previous = dict(workspace.context.metadata)
    previous_store = workspace.store
    previous_store.append_message(role="user", content="old conversation")
    workspace._task_state.begin(AgentChatRequest("old-task", previous_store.session_id, "old"),
                                {"context_payload": workspace._context_payload()})
    drained = coordination_execution.owner_drained
    monkeypatch.setattr(coordination_execution, "owner_drained",
                        lambda owner: owner is not workspace and drained(owner))
    controller.close_active()
    controller.open_selected(configuration={"subject_id": "ready"})
    # Deliberately no Qt event processing between close/reopen: stale render
    # events must not hide a changed attachment that reused fixture session IDs.
    qtbot.waitUntil(lambda: window._agent_binding.runtime is None)
    with pytest.raises(ValueError, match="scope_changed"):
        adapter.context_metadata()
    fresh = _open(window, qtbot)
    assert fresh.store.session_id != previous_store.session_id
    assert fresh.context.session_id == fresh.store.session_id
    assert fresh.context.subject_id == previous["runtime_workbench_session_id"]
    assert fresh._task_state.phase == "idle" and not fresh._task_state.task_id
    assert not fresh.store.load_messages()
    fresh_id = fresh.store.session_id
    fresh.conversations.open(previous_store.session_id)
    assert fresh.store.session_id == fresh_id
    assert isValid(workspace) and not workspace.isVisible()
    monkeypatch.setattr(coordination_execution, "owner_drained", drained)
    qtbot.waitUntil(lambda: not isValid(workspace))
    fresh.views.task_edit.setPlainText("current draft")
    fresh.conversations.open(previous_store.session_id)
    assert fresh.store.session_id == previous_store.session_id
    assert fresh.store.load_messages()[-1]["content"] == "old conversation"
    assert not fresh._task_state.task_id and fresh._task_state.phase == "idle"
    assert fresh.context.metadata["runtime_workbench_owner_id"] != previous["runtime_workbench_owner_id"]
    fresh.conversations.open(fresh_id)
    assert fresh.views.task_edit.toPlainText() == "current draft"
    assert fresh.context.metadata["runtime_workbench_attachment_generation"] != previous["runtime_workbench_attachment_generation"]
    assert fresh.context.metadata["runtime_workbench_owner_id"] != previous["runtime_workbench_owner_id"]
    _close(window, controller, qtbot)


def test_runtime_close_retires_agent_until_cancelled_worker_is_idle(qtbot, monkeypatch):
    from ui_common.application_shutdown import ApplicationShutdownBarrier
    confirmations = []
    monkeypatch.setattr(ApplicationShutdownBarrier, "_ask_task_confirmation",
        lambda _self, descriptions, window: confirmations.append(window) or True)
    window, controller, _provider = _window(qtbot, settings=_settings(), register=False)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    workspace = _open(window, qtbot)
    adapter = workspace.runtime.action_router.adapters["runtime_workbench"]
    busy = {"value": True}
    monkeypatch.setattr(workspace, "is_chat_busy", lambda: busy["value"])
    _close(window, controller, qtbot)
    qtbot.waitUntil(lambda: not isValid(window))
    assert isValid(workspace) and workspace.parent() is None
    assert len(confirmations) <= 1  # Retirement never adds another prompt.
    with pytest.raises(ValueError, match="scope_changed"):
        adapter.context_metadata()
    busy["value"] = False
    qtbot.waitUntil(lambda: not isValid(workspace))


def test_explicit_reopen_recovers_changed_capability_surface_in_same_session(qtbot, monkeypatch):
    from tests.test_agent_runtime_workbench import Provider, apply_run
    class ObservedProvider(Provider):
        def descriptors(self, context):
            return tuple(replace(row, configuration_schema={"type": "object", "properties": {
                "subject_id": {"type": "string"}}}) for row in super().descriptors(context))
    provider = ObservedProvider()
    controller = RunInspectionController(RuntimeTargetCatalog((provider,)), RuntimeCatalogContext(
        program_mode="general", target_configurations={"tests.target": {"subject_id": "ready"}}))
    controller.open_selected(configuration={"subject_id": "ready"})
    settings = _settings()
    settings.set_setting("ai_agent.policy.automation_execution_enabled", True)
    window = RunInspectionWindow(controller, settings_manager=settings)
    qtbot.addWidget(window)
    window.show()
    original = _open(window, qtbot)
    adapter = original.runtime.action_router.adapters["runtime_workbench"]
    issued = apply_run(original.runtime, original.context, adapter.port)
    original._delegated_execution.waiter.start("runtime.workbench.command_status",
        {key: issued[key] for key in ("command_id", "correlation_id")})
    assert original._delegated_execution.waiter.active
    identity = adapter.context_metadata()
    generation = controller.attachment_generation
    target = provider.last_backend.describe_target()
    changed = replace(target, capabilities=tuple(replace(cap,
        command_payload_schema={"type": "object", "additionalProperties": False,
            "properties": {"reviewed": {"type": "boolean"}}, "required": ["reviewed"]})
        if cap.capability_id == "fixture.run" else cap for cap in target.capabilities))
    monkeypatch.setattr(provider.last_backend, "describe_target", lambda: changed)
    with pytest.raises(ValueError, match="scope_changed"):
        adapter.capture_turn_revision()
    fresh = _open(window, qtbot)
    assert fresh.runtime is not original.runtime
    assert fresh.store.session_id != original.store.session_id
    assert controller.attachment_generation == generation
    assert fresh.context.metadata["runtime_workbench_session_id"] == identity["runtime_workbench_session_id"]
    assert fresh.context.metadata["runtime_workbench_owner_id"] != identity["runtime_workbench_owner_id"]
    assert provider.last_backend.cancelled == [issued["command_id"]]
    assert provider.last_backend.jobs[issued["command_id"]]["state"] == "cancelled"
    assert provider.last_backend.global_stops == 0
    with pytest.raises(ValueError, match="scope_changed"):
        adapter.capture_turn_revision()
    _close(window, controller, qtbot)
