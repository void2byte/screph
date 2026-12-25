"""A plugin can append a draft without model dispatch or changing task authority."""
from dataclasses import replace

import pytest

from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from ai_agent.ui.plugin_ports import build_plugin_services
from tests.test_ai_agent_workspace_gui_flow import _FakeWorkspaceActionRuntime, _build_context_snapshot


@pytest.fixture
def workspace(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("application_plugins.catalog.load_contributions", lambda _kind: ())
    window = AgentWorkspaceWindow(runtime=_FakeWorkspaceActionRuntime(), context=_build_context_snapshot(),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="plugin-test"),
        state_store=AgentWorkspaceStateStore(tmp_path / "workspace_state.json"))
    qtbot.addWidget(window)
    return window


def test_plugin_draft_preserves_input_and_rejects_old_revision(workspace):
    port = build_plugin_services(workspace)["agent.workspace"](lambda: None)
    sent = []
    workspace.task_submitted.connect(sent.append)
    before = port.snapshot()
    workspace.set_initial_task("human draft")
    with pytest.raises(ValueError, match="stale_draft"):
        port.stage_task("lost update", expected_draft_revision=before["draft_revision"])
    current = port.snapshot()
    receipt = port.stage_task("plugin task", expected_draft_revision=current["draft_revision"])
    assert workspace.views.task_edit.toPlainText() == "human draft\n\nplugin task"
    assert not receipt["task_submitted"] and receipt["task_kind"] == "program"
    assert not sent and not workspace.is_chat_busy()
    assert "text" not in port.snapshot() and "history" not in port.snapshot()


def test_context_switch_revokes_old_port_and_new_port_can_stage(workspace):
    factory = build_plugin_services(workspace)["agent.workspace"]
    port = factory(lambda: None)
    original = workspace.context
    workspace.set_invocation_context(replace(original, subject_id="other-node"))
    with pytest.raises(RuntimeError, match="stale"):
        port.snapshot()
    current = factory(lambda: None)
    assert current.stage_task("new scope", expected_draft_revision=current.snapshot()["draft_revision"])["task_kind"] == "program"


def test_lease_revocation_and_busy_draft_cannot_write(workspace, monkeypatch):
    active = [True]
    def guard():
        if not active[0]:
            raise RuntimeError("inactive")
    port = build_plugin_services(workspace)["agent.workspace"](guard)
    revision = port.snapshot()["draft_revision"]
    with monkeypatch.context() as scoped:
        scoped.setattr(workspace, "is_chat_busy", lambda: True)
        with pytest.raises(RuntimeError, match="busy"):
            port.stage_task("new task", expected_draft_revision=revision)
    active[0] = False
    with pytest.raises(RuntimeError, match="inactive"):
        port.stage_task("new task", expected_draft_revision=revision)
    assert not workspace.views.task_edit.toPlainText()
