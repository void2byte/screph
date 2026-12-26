from dataclasses import replace

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget, QGroupBox, QVBoxLayout

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.external.client import ScrephClient
from ai_agent.ui.workspace import AgentWorkspaceWindow
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import action_binding, gated_surface
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, remote, payload


def _owner(qtbot, settings):
    root = QWidget()
    qtbot.addWidget(root)
    layout = QVBoxLayout(root)
    child = QGroupBox("Owner title", root)
    layout.addWidget(child)
    surface = gated_surface("fixture.panel", child, layout=layout, get_title=child.title, set_title=child.setTitle)
    action = QAction("Open owner help", root)
    calls = []
    action.triggered.connect(lambda: calls.append(True))
    host = install_workspace_host(root, workspace_kind="fixture", services={}, contributions=[],
        settings_manager=settings, surfaces=[surface], actions=[action_binding("fixture.help", action, agent_invocable=True),
            action_binding("fixture.private", action)])
    return root, child, surface, host, action, calls


def test_external_presentation_review_actual_widget_reset_and_owner_action(commands, qtbot, tmp_path):
    root, child, surface, host, action, calls = _owner(qtbot, commands.settings)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=replace(commands.context, competence="application"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "state.json"))
    qtbot.addWidget(window)
    mode = window.views.task_mode_combo
    mode.setCurrentIndex(mode.findData("manual"))
    window.views.task_edit.setPlainText("Adjust the selected workspace presentation.")
    window.views.codex_desktop_btn.click()
    session = window._chat_execution.external
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        def call(kind, arguments):
            return payload(remote(qtbot, lambda: client.call(kind, arguments)))
        assert call("workspace.view", {})["output"] == {"window": None}
        listed = call("workspace.list", {})["output"]["workspaces"]
        ref = next(row["workspace_ref"] for row in listed if row["kind"] == "fixture")
        assert ref == host.workspace_ref
        blocked = call("workspace.set_surface", {"workspace_ref": ref, "expected_revision": 1,
                                                  "surface_id": "fixture.panel", "visible": False})
        assert blocked["error_code"] == "workspace.read_required"
        def review(kind, extra):
            state = call("workspace.inspect", {"workspace_ref": ref})["output"]
            result = call(kind, {"workspace_ref": ref, "expected_revision": state["revision"], **extra})
            assert result["status"] == "preview", result
            qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation")
            record = next(row for row in reversed(window.store.load_actions()) if row.get("action_kind") == kind
                and row.get("metadata", {}).get("phase") == "proposed_action")
            applied = window._approve_action_record(record)
            assert applied.status is ActionStatus.APPLIED
            qtbot.waitUntil(lambda: session.waiting and window._task_state.phase == "running")
            return applied.output_payload
        review("workspace.set_surface", {"surface_id": "fixture.panel", "visible": False, "title": "Reviewed title"})
        assert child.title() == "Reviewed title" and not surface.visible()
        review("workspace.reset_surface", {"surface_id": "fixture.panel"})
        assert child.title() == "Owner title" and surface.visible()
        receipt = review("workspace.invoke_action", {"action_id": "fixture.help"})
        assert calls == [True]
        assert receipt["invoked"] and receipt["domain_execution_verified"] is False
        assert receipt["task_submitted"] is False
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=15000)
        window.close()
        host.shutdown()


@pytest.mark.parametrize("change", ["owner_revision", "host_closed", "request_context", "private_action"])
def test_presentation_preview_never_retargets_or_borrows_plugin_scope(commands, qtbot, change):
    root, child, surface, host, action, calls = _owner(qtbot, commands.settings)
    adapter = commands.runtime.action_router.adapters["workspace_presentation"]
    registry = commands.runtime.action_router.registry
    spec = registry.get("workspace.invoke_action")
    context = replace(commands.context, session_id="presentation-test")
    inspected = adapter.apply(ActionRequest("workspace.inspect", {"workspace_ref": host.workspace_ref}, context=context), registry.get("workspace.inspect"))
    args = {"workspace_ref": host.workspace_ref, "expected_revision": inspected.output_payload["revision"],
            "action_id": "fixture.private" if change == "private_action" else "fixture.help"}
    request = ActionRequest(spec.kind, args, context=context)
    preview = adapter.preview(request, spec)
    if change == "private_action":
        assert preview.status is ActionStatus.BLOCKED and not calls
        host.shutdown()
        return
    assert preview.status is ActionStatus.PREVIEW
    if change == "owner_revision":
        action.setEnabled(False)
    elif change == "host_closed":
        host.shutdown()
    elif change == "request_context":
        request = replace(request, context=replace(commands.context, session_id="another-task"))
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.BLOCKED and not calls
    adapter.release_overlays()
    host.shutdown()
