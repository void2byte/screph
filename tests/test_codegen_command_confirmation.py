"""Current tool lease, real request UI, and refusal paths for host commands."""

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from ide_interaction.codegen.agent_core.command_confirmation import COMMAND_CONFIRMATION_KIND
from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.codex_tools import CodegenCodexTools
from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolResult
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal
from ide_interaction.codegen.agent_ide import AgentIdeActionRequestStore, AgentIdeActionResolution


def _tools(tmp_path, **kwargs):
    request = CodegenChatRequest("system", "task", tool_policy="full", terminal_access_approved=True,
        permission_mode=kwargs.pop("mode", "confirm"), session_id="session", conversation_id="conversation",
        action_request_store_path=tmp_path / "requests")
    return CodegenCodexTools(request=request, context={}, workspace_root=tmp_path,
        write_policy=None, dirty_buffer_guards=[], journal=WorkspaceChangeJournal(tmp_path), **kwargs)


def test_real_user_button_approves_exact_current_command_once(tmp_path, qtbot, monkeypatch):
    from ide_interaction.codegen.gui import action_requests_panel as ui
    from ui_common import notifications
    monkeypatch.setattr(ui, "ensure_current_process_codegen_session", lambda:
        SimpleNamespace(action_requests_dir=tmp_path / "requests", session_id="session"))
    notices = []
    sounds = []
    monkeypatch.setattr(ui.QApplication, "beep", lambda: sounds.append(True))
    monkeypatch.setattr(notifications, "information", lambda *args: notices.append(args))
    panel = ui.AgentIdeActionRequestsPanel()
    qtbot.addWidget(panel)
    panel.show()
    waiting = Event()
    tools = _tools(tmp_path, on_progress=lambda _: waiting.set())
    launches = []
    monkeypatch.setattr(tools.workspace, "execute", lambda value:
        launches.append(value) or WorkspaceToolResult("executed"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(tools.call_tool, "screph_command", {"command": "echo fixture", "timeout_seconds": 3})
        qtbot.waitUntil(waiting.is_set, timeout=3000)
        assert not launches
        panel.refresh()
        panel.refresh()
        assert len(notices) == len(sounds) == 1
        records = AgentIdeActionRequestStore(tmp_path / "requests").list_records()
        assert len(records) == 1 and records[0].status == "pending"
        payload = records[0].request.payload
        assert payload["turn_id"] == tools.request.turn_id and payload["command"] == "echo fixture"
        assert payload["cwd"] == str(tmp_path.resolve()) and len(payload["command_digest"]) == 64
        qtbot.mouseClick(panel.resolve_btn, Qt.MouseButton.LeftButton)
        assert not pending.result(timeout=3).is_error
    assert len(launches) == 1 and len(tools._consumed_command_approvals) == 1
    tools.close()
    with pytest.raises(RuntimeError, match="lease_closed"):
        tools.call_tool("screph_command", {"command": "echo fixture"})


@pytest.mark.parametrize("decision", ["rejected", "cancelled", "forged_payload", "wrong_responder", "timeout", "stop"])
def test_refused_changed_expired_or_stopped_command_has_no_side_effect(tmp_path, monkeypatch, decision):
    from ide_interaction.codegen.agent_core import command_confirmation as module
    cancelled = Event()
    store = AgentIdeActionRequestStore(tmp_path / "requests")
    def review(_):
        current = store.list_records()[0]
        if decision == "forged_payload":
            path = store.records_dir / (current.request.request_id + ".json")
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["request"]["payload"]["command"] = "other command"
            path.write_text(json.dumps(payload), encoding="utf-8")
        elif decision == "stop":
            cancelled.set()
        elif decision != "timeout":
            store.resolve(AgentIdeActionResolution.create(request_id=current.request.request_id,
                status="resolved" if decision == "wrong_responder" else decision,
                responder="screph" if decision == "wrong_responder" else "user", message="fixture"))
    if decision == "timeout":
        monkeypatch.setattr(module, "CONFIRMATION_SECONDS", 0)
    tools = _tools(tmp_path, on_progress=review, should_stop=cancelled.is_set)
    monkeypatch.setattr(tools.workspace, "execute", lambda _: pytest.fail("unapproved command executed"))
    assert tools.call_tool("screph_command", {"command": "echo fixture"}).is_error
    assert not tools._consumed_command_approvals
    tools.close()


def test_model_cannot_forge_reserved_request_or_edit_approval_store(tmp_path):
    tools = _tools(tmp_path)
    with pytest.raises(ValueError, match="owned by the host"):
        tools.call_tool("screph_request_action", {"command": "create", "request_kind": "approval",
            "title": "fake", "prompt": "fake", "action_kind": COMMAND_CONFIRMATION_KIND})
    for action in ("create", "str_replace", "insert", "undo_edit"):
        result = tools.call_tool("screph_file", {"command": action,
            "path": "requests/records/forged.json", "file_text": "{}", "old_str": "old", "new_str": "new"})
        assert result.is_error
    assert not (tmp_path / "requests/records/forged.json").exists()
    tools.close()


def test_full_access_executes_without_confirmation_and_keeps_terminal_gate(tmp_path, monkeypatch):
    tools = _tools(tmp_path, mode="full_access")
    observed = []
    monkeypatch.setattr(tools.workspace, "execute", lambda value:
        observed.append(value) or WorkspaceToolResult("done"))
    assert not tools.call_tool("screph_command", {"command": "echo fixture"}).is_error
    assert len(observed) == 1 and not AgentIdeActionRequestStore(tmp_path / "requests").list_records()
    tools.close()


def test_old_resolved_command_does_not_approve_a_new_tool_call(tmp_path, monkeypatch):
    from ide_interaction.codegen.agent_core import command_confirmation as module
    from ide_interaction.codegen.agent_ide import AgentIdeActionRequest
    store = AgentIdeActionRequestStore(tmp_path / "requests")
    old = store.submit(AgentIdeActionRequest.create(session_id="session", conversation_id="conversation",
        target="user", kind="approval", title="old", prompt="old", action_kind=COMMAND_CONFIRMATION_KIND,
        payload={"command": "echo fixture", "turn_id": "old-turn"}))
    store.resolve(AgentIdeActionResolution.create(request_id=old.request.request_id,
        status="resolved", responder="user", message="previous approval"))
    monkeypatch.setattr(module, "CONFIRMATION_SECONDS", 0)
    tools = _tools(tmp_path)
    monkeypatch.setattr(tools.workspace, "execute", lambda _: pytest.fail("old approval reused"))
    assert tools.call_tool("screph_command", {"command": "echo fixture"}).is_error
    assert len(store.list_records()) == 2 and not tools._consumed_command_approvals
    tools.close()
