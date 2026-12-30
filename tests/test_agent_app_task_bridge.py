"""One MCP connection admits and operates a task through the original dispatcher."""
import pytest
from jsonschema import ValidationError, validate
from PySide6.QtCore import QObject

from ai_agent.external.bootstrap import ApplicationControl
from ai_agent.external.client import ScrephClient
from ai_agent.external.control_task_bridge import call_task, task_tool_schema
from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpCall, McpClient, McpToolResult, McpToolSpec
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, remote, payload, drain


def test_bootstrap_routes_task_catalog_read_review_and_stop(commands, qapp, qtbot, tmp_path, monkeypatch):
    import ai_agent.ui.selector_integration as integration
    application = QObject()
    application.app, application.settings_manager = qapp, commands.settings
    directory = tmp_path / "control"
    directory.mkdir()
    broker = ApplicationControl(application, directory)
    broker.mark_ready()
    selector = object()
    monkeypatch.setattr(broker, "_selector", lambda: selector)
    monkeypatch.setattr(integration, "ensure_selector_agent_runtime", lambda _: commands.runtime)
    monkeypatch.setattr(integration, "build_selector_context", lambda _: commands.context)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("codex_agent.permission_mode", "confirm")
    from ai_agent.external import codex_wake
    notices = []
    monkeypatch.setattr(codex_wake, "_queue", lambda settings, thread, notice, pictures: notices.append((thread, notice)))
    first, last = "2bf92634-647f-4d4b-b06c-b5c0373598fa", "67a2e8a7-b117-4237-81ec-2d60e265816c"
    monkeypatch.setenv("CODEX_THREAD_ID", first)
    client = ScrephClient(broker.descriptor)
    session = None
    try:
        opened = payload(remote(qtbot, lambda: client.tool("screph_app_open_task", {
            "idempotency_key": "entry-bridge", "objective": "Inspect and rename an element",
            "execution": "external", "mode": "manual", "artifact_consent": False})))
        task_id = opened["control_task_id"]
        code = opened["conversation_id"]
        assert broker._codex_wake._routes[code] == ("", first)
        monkeypatch.setenv("CODEX_THREAD_ID", last)
        window = broker._tasks[task_id].window
        session = window._chat_execution.external
        qtbot.waitUntil(lambda: session.bundle is not None and session.server._server.started, timeout=30000)
        def task(tool, arguments=None, identity=task_id):
            return payload(remote(qtbot, lambda: client.tool("screph_app_task_tool", {
                "task_id": identity, "tool": tool, "arguments": arguments or {}})))
        context = task("screph_context")
        assert context["task"] == "Inspect and rename an element"
        assert "screph_app_inbox" in context["application_instructions"]
        assert "screph_app_reply" in context["application_instructions"]
        assert "canvas.query_elements" in {row["name"] for row in task("screph_catalog")["tools"]}
        query = task("screph_call", {"name": "canvas.query_elements", "arguments": {
            "conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]}})["output"]
        assert query["total_count"] == 1
        result = task("screph_call", {"name": "canvas.rename_elements", "arguments": {
            "query_ref": query["query_ref"], "mode": "replace", "text": "Not approved"}})
        assert result["status"] == "preview"
        qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=10000)
        assert not window._task_state.snapshot().get("decisions")
        assert task("screph_context", identity="another-task")["error_code"] == "agent.control.task_unknown"
        payload(remote(qtbot, lambda: client.tool("screph_app_cancel_task", {"task_id": task_id})))
        monkeypatch.setenv("CODEX_THREAD_ID", first)
        stopped = task("screph_context")
        message = broker._conversations.send(code, "new private instruction after the task")
        qtbot.waitUntil(lambda: len(notices) == 1, timeout=5000)
        assert notices[0][0] == last and message in notices[0][1] and "private instruction" in notices[0][1]
        assert stopped["error_code"] in {"agent.control.task_inactive", "agent.control.task_connection_unavailable"}
    finally:
        broker.close()
        if session is not None:
            drain(qtbot, session)
        qtbot.waitUntil(lambda: broker.cleanup_complete, timeout=20000)


def test_bridge_preserves_mcp_images_and_does_not_retry_unknown_effect():
    calls, received = [], McpCall(McpClient("Codex"))
    content = [{"type": "text", "text": "approved context"},
               {"type": "image", "data": "iVBORw==", "mimeType": "image/png"}]

    def tool(name, arguments, call):
        calls.append((name, call))
        if name == "screph_context":
            return McpToolResult(content, is_error=True)
        raise RuntimeError("private path")

    server = AuthenticatedLoopbackMcpServer(server_name="task", call_tool=tool, pass_call=True,
        catalog=lambda: (McpToolSpec("screph_context", "", {"type": "object"}),))
    outcome = call_task(server, "screph_context", {}, received)
    assert list(outcome.content) == content and outcome.is_error
    outcome = call_task(server, "screph_call", {"name": "canvas.some_action"}, received)
    assert (outcome["status"], outcome["error_code"]) == ("failed", "agent.control.task_call_failed")
    assert "private" not in str(outcome)
    assert calls == [("screph_context", received), ("screph_call", received)]


@pytest.mark.parametrize("value", [
    {"task_id": "t", "tool": "eval", "arguments": {}},
    {"task_id": "t", "tool": "screph_context", "arguments": {"unexpected": True}},
    {"task_id": "t", "tool": "screph_finish", "arguments": {}},
    {"task_id": "t", "tool": "screph_status", "arguments": {}, "descriptor": "/other"},
])
def test_bridge_uses_original_six_schemas(value):
    with pytest.raises(ValidationError):
        validate(value, task_tool_schema())
