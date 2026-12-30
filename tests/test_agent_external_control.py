"""Authenticated application bootstrap and task admission without GUI activation."""
import pytest
from PySide6.QtCore import QObject

from ai_agent.external.bootstrap import ApplicationControl, _GuiCall
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import ConnectionError
from ai_agent.external.control_catalog import control_catalog
from ai_agent.chat import AgentWorkspaceStore, AgentWorkspaceStateStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, remote, payload, drain


def test_control_auth_exact_descriptor_and_revocation(qapp, qtbot, tmp_path):
    application = QObject()
    application.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    broker = ApplicationControl(application, directory)
    broker.mark_ready()
    try:
        client = ScrephClient(broker.descriptor)
        result = payload(remote(qtbot, lambda: client.tool("screph_app_status")))
        assert result["instance_id"] == broker.instance_id
        assert result["descriptor"] == str(broker.descriptor)
        names = {item["name"] for item in remote(qtbot, lambda: client.rpc("tools/list"))["tools"]}
        assert names == {item.name for item in control_catalog()}
        assert not any("eval" in name for name in names)
        assert payload(remote(qtbot, lambda: client.tool("screph_app_task_status", {"task_id": "missing"})))["error_code"] == "agent.control.task_unknown"
    finally:
        broker.close()
        qtbot.waitUntil(lambda: not broker._cleanup.is_alive(), timeout=20000)
    assert not broker.descriptor.exists()
    with pytest.raises(ConnectionError):
        client.tool("screph_app_status")


def test_stopped_gui_dispatch_has_no_effect(qapp, qtbot, tmp_path, monkeypatch):
    application = QObject()
    application.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    broker = ApplicationControl(application, directory)
    calls = []
    monkeypatch.setattr(broker, "_execute", lambda *_: calls.append(True))
    call = _GuiCall("screph_app_open_task", {}, stopped=lambda: "agent.control.cancelled")
    broker._dispatch(call)
    assert call.done.is_set() and not calls and call.result is None
    broker.close()
    qtbot.waitUntil(lambda: not broker._cleanup.is_alive(), timeout=20000)


def test_controlled_external_task_uses_review_without_desktop(commands, tmp_path, qtbot, monkeypatch):
    from runtime.agent_hosts.codex import desktop
    monkeypatch.setattr("ai_agent.ui.chat_execution.create_agent_chat_worker",
                        lambda **_: pytest.fail("MCP execution must not start an embedded model"))
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    from ai_agent.ui.execution_surface import selected_surface
    previous = selected_surface(commands.settings)
    opened = []
    monkeypatch.setattr(desktop, "open_workspace", lambda *a, **k: opened.append(True))
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "dedicated", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "dedicated-state.json"))
    qtbot.addWidget(window)
    state = window.start_controlled_task("Inspect and rename the short element", execution="external",
                                         mode="delegated", artifact_consent=False)
    session = window._chat_execution.external
    assert state["status"] == "running" and session is not None
    try:
        qtbot.waitUntil(lambda: session.bundle is not None and session.server._server.started, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        query = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {
            "conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})))["output"]
        payload(remote(qtbot, lambda: client.call("canvas.rename_elements", {
            "query_ref": query["query_ref"], "mode": "replace", "text": "Controlled rename"})))
        qtbot.waitUntil(lambda: session.waiting and bool(window._task_state.snapshot()["decisions"]), timeout=10000)
        status = window.controlled_task_status()
        assert status["task"]["decisions"][-1]["status"] == "applied"
        assert status["connection"]["descriptor"] == str(session.bundle.connection_path)
        assert not opened
        assert selected_surface(commands.settings) == previous
    finally:
        window.cancel_controlled_task()
        drain(qtbot, session)
        qtbot.waitUntil(lambda: window.controlled_workspace_ready()["drained"], timeout=30000)
        window.close()


@pytest.mark.parametrize("closed", [False, True])
def test_external_continuation_requires_a_live_external_session(qapp, monkeypatch, closed):
    from threading import Event
    from types import SimpleNamespace
    from ai_agent.ui.chat_execution import AgentChatExecution

    monkeypatch.setattr("ai_agent.ui.chat_execution.create_agent_chat_worker",
                        lambda **_: pytest.fail("No embedded fallback is authorized"))
    execution = AgentChatExecution(object())
    if closed:
        event = Event(); event.set()
        execution.external = SimpleNamespace(closed=event, waiting=False)
    with pytest.raises(RuntimeError, match="agent.external_session_unavailable"):
        execution.continue_external(object(), object())
    assert not execution._handles
    execution.external = None


def test_closed_external_session_does_not_start_embedded_worker(qapp, qtbot, monkeypatch):
    from threading import Event
    from types import SimpleNamespace
    from ai_agent.ui.chat_execution import AgentChatExecution

    monkeypatch.setattr("ai_agent.ui.chat_execution.create_agent_chat_worker",
                        lambda **_: pytest.fail("No embedded fallback is authorized"))
    execution = AgentChatExecution(object())
    event = Event(); event.set()
    execution.external = SimpleNamespace(closed=event, waiting=False, cancel=lambda: None,
                                        _cleanup_thread=SimpleNamespace(is_alive=lambda: False))
    with pytest.raises(RuntimeError, match="agent.external_session_closed"):
        execution.start(object(), object())
    qtbot.waitUntil(lambda: execution.drained)
    assert not execution._handles


@pytest.mark.parametrize("terminal_phase", [None, "blocked"])
def test_broker_idempotency_and_cancel_are_bound_to_exact_task(commands, tmp_path, qtbot, monkeypatch, qapp, terminal_phase):
    import ai_agent.ui.selector_integration as integration
    application = QObject()
    application.app, application.settings_manager = qapp, commands.settings
    directory = tmp_path / "control"
    directory.mkdir()
    broker = ApplicationControl(application, directory)
    broker.mark_ready()
    owner = object()
    monkeypatch.setattr(broker, "_selector", lambda: owner)
    monkeypatch.setattr(integration, "ensure_selector_agent_runtime", lambda _owner: commands.runtime)
    monkeypatch.setattr(integration, "build_selector_context", lambda _owner: commands.context)
    args = {"idempotency_key": "one", "objective": "Inspect Canvas", "execution": "external",
            "artifact_consent": False}
    client = ScrephClient(broker.descriptor)
    session = None
    try:
        first = payload(remote(qtbot, lambda: client.tool("screph_app_open_task", args)))
        again = payload(remote(qtbot, lambda: client.tool("screph_app_open_task", args)))
        assert first["control_task_id"] == again["control_task_id"]
        assert len(broker._tasks) == 1
        assert broker._tasks[first["control_task_id"]].mode == "delegated"  # nobody has asked to approve changes
        window = broker._tasks[first["control_task_id"]].window
        session = window._chat_execution.external
        assert payload(remote(qtbot, lambda: client.tool("screph_app_open_task", {**args, "objective": "Different"})))["error_code"] == "agent.control.idempotency_conflict"
        assert payload(remote(qtbot, lambda: client.tool("screph_app_open_task", {**args, "idempotency_key": "two"})))["error_code"] == "agent.control.task_active"
        assert payload(remote(qtbot, lambda: client.tool("screph_app_open_document", {
            "path": str(tmp_path / "x.png"), "kind": "image", "expected_revision": "b" * 64, "sha256": "a" * 64})))["error_code"] == "agent.control.task_active"
        if terminal_phase:
            window._chat_execution.cancel()
            window._delegated_execution.revoke("turn_stale")
            window._task_state.phase = terminal_phase
            window._controlled_error = "turn_stale"
        named = {"task_id": first["control_task_id"]}
        stopped = payload(remote(qtbot, lambda: client.tool("screph_app_cancel_task", named)))
        assert stopped["status"] == "stop_requested" and stopped["control_task_id"] == first["control_task_id"]
        cancelled = payload(remote(qtbot, lambda: client.tool("screph_app_task_status", named)))
        assert cancelled["status"] == (terminal_phase or "cancelled")
        assert cancelled["control_released"] is True
        if terminal_phase:
            assert cancelled["task"]["phase"] == terminal_phase
            assert cancelled["error_code"] == "turn_stale"
        qtbot.waitUntil(lambda: window.controlled_workspace_ready()["drained"], timeout=20000)
        assert payload(remote(qtbot, lambda: client.tool("screph_app_open_task", args)))["status"] == (terminal_phase or "cancelled")
        window.views.task_edit.clear()  # Explicitly discard the restored cancelled draft in this test.
        replacement = payload(remote(qtbot, lambda: client.tool("screph_app_open_task", {**args, "idempotency_key": "replacement"})))
        assert replacement["control_task_id"] != first["control_task_id"]
        assert replacement["status"] == "running"
        assert broker._tasks[replacement["control_task_id"]].window is window
    finally:
        broker.close()
        qtbot.waitUntil(lambda: not broker._cleanup.is_alive(), timeout=20000)
        if session is not None:
            qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=20000)
        for record in broker._tasks.values():
            window = record.window
            if window is None:
                continue
            remaining = window._chat_execution.external
            if remaining is not None:
                remaining.cancel()
                qtbot.waitUntil(lambda: not remaining._cleanup_thread.is_alive(), timeout=20000)
            window.views.task_edit.clear()  # Explicit fixture cleanup of a cancelled draft.
            window.views.frame_attachment.clear()
            window.close()


def test_controlled_embedded_task_overrides_only_its_execution(commands, tmp_path, qtbot, monkeypatch):
    from ai_agent.chat.contracts import AgentChatResult
    from ai_agent.ui.execution_surface import selected_surface
    from runtime.agent_hosts.codex import desktop
    commands.settings.set_setting("ai_agent.agent.execution_surface", "codex_desktop")
    opened = []
    monkeypatch.setattr(desktop, "open_workspace", lambda *a, **k: opened.append(True))
    monkeypatch.setattr(commands.runtime, "run_chat_request", lambda request, **_: AgentChatResult(
        request.request_id, request.session_id, "completed", answer="Embedded owner result"))
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "embedded", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "embedded-state.json"))
    qtbot.addWidget(window)
    state = window.start_controlled_task("Inspect Canvas", execution="embedded", mode="manual", artifact_consent=False)
    assert state["status"] == "running"
    qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=20000)
    state = window.controlled_task_status()
    assert state["status"] == "completed"
    assert state["result"]["answer"] == "Embedded owner result"
    assert not opened and window._chat_execution.external is None
    assert selected_surface(commands.settings) == "codex_desktop"
    window.close()
