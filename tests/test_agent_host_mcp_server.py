import asyncio
import base64
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from runtime.agent_hosts import mcp_server
from runtime.agent_hosts.mcp_server import (
    AuthenticatedLoopbackMcpServer,
    McpToolResult,
    McpToolSpec,
)


def _catalog():
    return (
        McpToolSpec(
            name="workspace.view",
            description="View a workspace path.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        ),
    )


def test_loopback_mcp_uses_actual_catalog_scoped_approval_and_images():
    calls = []

    def call_tool(name, arguments):
        calls.append((name, dict(arguments)))
        return McpToolResult(
            content=(
                {"type": "text", "text": "image follows"},
                {
                    "type": "image",
                    "data": base64.b64encode(b"png-bytes").decode("ascii"),
                    "mimeType": "image/png",
                },
            )
        )

    with AuthenticatedLoopbackMcpServer(
        server_name="test_workspace",
        catalog=_catalog,
        call_tool=call_tool,
    ) as server:
        config = server.config
        assert config["enabled_tools"] == ["workspace.view"]
        assert config["tools"] == {"workspace.view": {"approval_mode": "approve"}}
        assert httpx.post(config["url"], json={}, trust_env=False).status_code == 403

        async def exercise():
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client

            async with httpx.AsyncClient(
                headers=config["http_headers"], trust_env=False
            ) as client:
                async with streamable_http_client(
                    config["url"], http_client=client
                ) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        listed = await session.list_tools()
                        assert [tool.name for tool in listed.tools] == [
                            "workspace.view"
                        ]
                        wrong = await session.call_tool("workspace.view", {})
                        assert wrong.is_error and not calls
                        assert wrong.content[0].text == "invalid_arguments: $: 'path' is a required property"
                        result = await session.call_tool(
                            "workspace.view", {"path": "assets/button.png"}
                        )
                        assert result.is_error is False
                        assert result.content[0].text == "image follows"
                        assert result.content[1].mime_type == "image/png"

        asyncio.run(exercise())
        server.close()
        assert (
            httpx.post(
                config["url"],
                headers=config["http_headers"],
                json={},
                trust_env=False,
            ).status_code
            == 403
        )

    assert calls == [("workspace.view", {"path": "assets/button.png"})]


def _unstarted_server():
    return AuthenticatedLoopbackMcpServer(
        server_name="test_workspace_start", catalog=_catalog,
        call_tool=lambda name, arguments: McpToolResult.text("done"),
    )


def test_start_waits_for_a_living_thread_on_a_loaded_computer(monkeypatch):
    server = _unstarted_server()
    scheduled, clock = threading.Event(), [0.0]

    def run():
        assert scheduled.wait(30)
        server._server.run(sockets=[server._socket])

    def sleep(seconds, real_sleep=time.sleep):
        if clock[0] < 25:
            clock[0] += 1
        else:
            scheduled.set()
            real_sleep(seconds)

    server._thread = threading.Thread(target=run, daemon=True)
    monkeypatch.setattr(mcp_server, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))

    with server:
        assert server._server.started


def test_start_fails_at_once_when_the_thread_has_died():
    server = _unstarted_server()
    server._thread = threading.Thread(target=lambda: None, daemon=True)
    started_at = time.monotonic()

    with pytest.raises(RuntimeError, match="could not start"):
        server.__enter__()
    assert time.monotonic() - started_at < mcp_server._START_TIMEOUT_SECONDS / 3


def test_close_revokes_new_calls_and_waits_for_inflight_callback():
    entered = threading.Event()
    release = threading.Event()
    callback_closed = threading.Event()

    def call_tool(name, arguments):
        entered.set()
        assert release.wait(60)
        return McpToolResult.text("finished")

    server = AuthenticatedLoopbackMcpServer(
        server_name="test_workspace_drain",
        catalog=_catalog,
        call_tool=call_tool,
        close_callback=callback_closed.set,
    )

    worker = threading.Thread(
        target=lambda: asyncio.run(
            server._run_callback(server._invoke, "workspace.view", {"path": "a.py"})
        )
    )
    worker.start()
    assert entered.wait(1)
    closer = threading.Thread(target=server.close)
    closer.start()
    time.sleep(0.1)
    assert callback_closed.is_set() is False
    release.set()
    worker.join(3)
    closer.join(3)

    assert worker.is_alive() is False
    assert closer.is_alive() is False
    assert callback_closed.is_set() is True
    server.__exit__()


def test_close_waits_for_worker_after_awaiting_mcp_task_is_cancelled():
    entered = threading.Event()
    release = threading.Event()
    callback_closed = threading.Event()

    def call_tool(name, arguments):
        entered.set()
        assert release.wait(3)
        return McpToolResult.text("finished")

    server = AuthenticatedLoopbackMcpServer(
        server_name="test_workspace_cancel_drain",
        catalog=_catalog,
        call_tool=call_tool,
        close_callback=callback_closed.set,
    )

    async def cancel_awaiting_task():
        task = asyncio.create_task(
            server._run_callback(server._invoke, "workspace.view", {"path": "a.py"})
        )
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        closer = threading.Thread(target=server.close)
        closer.start()
        await asyncio.sleep(0.1)
        assert callback_closed.is_set() is False
        release.set()
        await asyncio.to_thread(closer.join, 3)
        assert closer.is_alive() is False

    asyncio.run(cancel_awaiting_task())
    assert callback_closed.is_set() is True
    server.__exit__()


def _client_headers(server, session, call=""):
    return {**server.config["http_headers"], "Mcp-Client-Name": "claude-code",
            "Screph-Client-Session": session, **({"Screph-Client-Call": call} if call else {})}


def _signal(server, headers, payload):
    url = server.config["url"].replace("/mcp/", "/signal/")
    return httpx.post(url, headers=headers, json=payload, timeout=100, trust_env=False).status_code


def _call_view(server, headers):
    reply = httpx.post(server.config["url"], headers={
        **headers, "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "workspace.view", "arguments": {"path": "a.py"}}},
        timeout=300, trust_env=False)
    return reply.json()["result"]["content"][0]["text"]


def test_cancel_reaches_only_the_named_call_of_its_own_client():
    entered, first, second = threading.Semaphore(0), "a" * 32, "b" * 32
    calls, answers = [], {}

    def call_tool(name, arguments, call):
        calls.append(call)
        entered.release()
        return McpToolResult.text("cancelled" if call.cancelled.wait(200) else "finished")

    with AuthenticatedLoopbackMcpServer(server_name="test_cancel", catalog=_catalog, call_tool=call_tool,
                                        pass_call=True, client_signal=lambda client, kind: None) as server:
        workers = {}
        for session in (first, second):
            workers[session] = threading.Thread(target=lambda session=session: answers.update(
                {session: _call_view(server, _client_headers(server, session, "7"))}))
            workers[session].start()
        assert entered.acquire(timeout=100) and entered.acquire(timeout=100)

        assert _signal(server, _client_headers(server, first), {"kind": "cancel", "call": "7"}) == 204
        workers[first].join(100)
        assert answers == {first: "cancelled"}
        assert _signal(server, _client_headers(server, second), {"kind": "cancel", "call": "7"}) == 204
        workers[second].join(100)

    assert answers[second] == "cancelled"
    assert {call.client.session for call in calls} == {first, second}
    assert {(call.client.name, call.call_id) for call in calls} == {("claude-code", "7")}


def test_a_stop_finds_a_thread_while_many_calls_wait(monkeypatch):
    monkeypatch.setattr("os.cpu_count", lambda: 1)  # a small computer
    waiting, release = threading.Semaphore(0), threading.Event()

    def call_tool(name, arguments, call):
        if call.call_id == "stop":
            return McpToolResult.text("stopped")
        waiting.release()
        release.wait(600)
        return McpToolResult.text("finished")

    with AuthenticatedLoopbackMcpServer(server_name="test_many", catalog=_catalog, call_tool=call_tool,
                                        pass_call=True, client_signal=lambda client, kind: None) as server:
        workers = [threading.Thread(target=_call_view, args=(server, _client_headers(server, "a" * 32, str(number))))
                   for number in range(8)]
        for worker in workers:
            worker.start()
        try:
            assert all(waiting.acquire(timeout=300) for _ in workers)
            assert _call_view(server, _client_headers(server, "a" * 32, "stop")) == "stopped"
        finally:
            release.set()
        for worker in workers:
            worker.join(100)


def test_client_signals_need_the_key_and_are_not_tool_calls():
    calls, signals = [], []
    with AuthenticatedLoopbackMcpServer(
            server_name="test_signals", catalog=_catalog, call_tool=lambda *args: calls.append(args),
            client_signal=lambda client, kind: signals.append((client.name, client.session, kind))) as server:
        headers = _client_headers(server, "c" * 32)
        assert _signal(server, headers, {"kind": "alive"}) == 204
        assert _signal(server, headers, {"kind": "bye"}) == 204
        assert _signal(server, {**headers, "Authorization": "Bearer wrong"}, {"kind": "alive"}) == 403
        assert _signal(server, {**headers, "Screph-Client-Session": "short"}, {"kind": "alive"}) == 400
        assert _signal(server, headers, {"kind": "stop"}) == 400
        assert _signal(server, headers, {"kind": "alive", "filler": "x" * 5000}) == 400

    assert signals == [("claude-code", "c" * 32, "alive"), ("claude-code", "c" * 32, "bye")]
    assert calls == []


def test_a_wrong_argument_is_named_from_the_variant_the_caller_has_chosen():
    from jsonschema import Draft202012Validator

    from ai_agent.external.control_task_bridge import task_tool_schema
    from runtime.agent_hosts.mcp_server import _wrong_argument

    call = {"task_id": "t", "tool": "screph_call", "arguments": {"action": "agent.use_competence", "arguments": {}}}
    wrong = _wrong_argument(next(Draft202012Validator(task_tool_schema()).iter_errors(call)))
    assert wrong.json_path == "$.arguments" and "'name' is a required property" in wrong.message
