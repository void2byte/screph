"""Offline multi-conversation peer exercising the actual stdio transport."""

import json
import sys
import time
import asyncio
import os


async def application_tool(config):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx.AsyncClient(headers=config['http_headers'], trust_env=False) as http:
        async with streamable_http_client(config['url'], http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await session.call_tool('screph_catalog', {})
                return await session.call_tool('screph_call', {'name':'canvas.rename', 'arguments':{'id':'element-1'}})


async def codegen_file_mutation(config, *, path):
    """Exercise the Codegen-owned MCP schema through the actual HTTP boundary."""
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx.AsyncClient(headers=config['http_headers'], trust_env=False) as http:
        async with streamable_http_client(config['url'], http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                if 'screph_file' not in {tool.name for tool in tools.tools}:
                    raise RuntimeError('Codegen file tool was not admitted')
                result = await session.call_tool(
                    'screph_file',
                    {
                        'command': 'create',
                        'path': path,
                        'file_text': 'print("written by scripted Codex")\n',
                    },
                )
                if result.is_error:
                    raise RuntimeError('Codegen MCP mutation was rejected')
                return result


async def codegen_terminal_command(config):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx.AsyncClient(headers=config['http_headers'], trust_env=False) as http:
        async with streamable_http_client(config['url'], http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                catalog = await session.list_tools()
                if 'screph_command' not in {tool.name for tool in catalog.tools}:
                    raise RuntimeError('Terminal tool was not admitted')
                command = (
                    "Set-Content -LiteralPath 'terminal-sentinel.txt' -Value 'tool-ok'; Write-Output 'terminal-tool-ok'"
                    if os.name == 'nt' else "printf tool-ok > terminal-sentinel.txt; echo terminal-tool-ok"
                )
                result = await session.call_tool('screph_command', {'command': command, 'timeout_seconds': 15})
                if result.is_error:
                    raise RuntimeError('Terminal command failed')
                return '\n'.join(item.text for item in result.content if item.type == 'text')

threads = {}
requests = []
answers = []
pending_commands = []


def send(value):
    print(json.dumps(value), flush=True)


def event(method, params):
    send({"method": method, "params": params})


for line in sys.stdin:
    packet = json.loads(line)
    if "method" not in packet:
        answers.append(packet)
        continue
    method = packet["method"]
    if "id" not in packet:
        continue
    params = packet.get("params", {})
    requests.append(packet)
    result = {}
    after = []
    if (method == "thread/start" and params.get("model") == "reject-thread"
            or method == "turn/start" and params.get("input", [{}])[0].get("text") == "reject-turn"):
        send({"id": packet["id"], "error": {"code": -32602, "message": "Fixture rejection before dispatch"}})
        continue
    if method == "thread/start":
        if params.get("model") == "late-thread":
            time.sleep(.3)
        tid = f"thread-{len(threads) + 1}"
        threads[tid] = {"turns": [], "background": False, "config": params.get("config", {})}
        event("thread/started", {"thread": {"id": tid}})
        result = {"thread": {"id": tid}, "model": params.get("model"),
                  "sandbox": {"type": "workspaceWrite" if params["sandbox"] == "workspace-write" else "readOnly"}}
    elif method == "thread/resume":
        threads[params["threadId"]]["config"] = params.get("config", {})
        result = {"thread": {"id": params["threadId"]}, "model": params.get("model")}
    elif method == "turn/start":
        tid = params["threadId"]
        turns = threads[tid]["turns"]
        turn = {"id": f"{tid}-turn-{len(turns) + 1}", "status": "inProgress"}
        turns.append(turn)
        scope = {"threadId": tid, "turnId": turn["id"]}
        event("turn/started", {"threadId": tid, "turn": turn})
        text = params.get("input", [{}])[0].get("text", "")
        if 'codex-fixture-terminal' in text:
            output = asyncio.run(codegen_terminal_command(threads[tid]['config']['mcp_servers']['screph_code']))
            event("item/agentMessage/delta", {**scope, "itemId": "message", "delta": output})
            event("item/completed", {**scope, "item": {"id": "message", "type": "agentMessage", "text": output}})
            text = "fast"
        if 'codex-fixture-mutate' in text:
            asyncio.run(codegen_file_mutation(
                threads[tid]['config']['mcp_servers']['screph_code'],
                path=f'generated_by_fixture_{len(turns)}.py',
            ))
            event("thread/tokenUsage/updated", {**scope, "tokenUsage": {
                "total": {"totalTokens": 120, "inputTokens": 100, "outputTokens": 20},
                "last": {"totalTokens": 120, "inputTokens": 100, "outputTokens": 20},
            }})
            event("item/agentMessage/delta", {**scope, "itemId": "message", "delta": "Native answer"})
            event("item/completed", {**scope, "item": {"id": "message", "type": "agentMessage", "text": "Native answer"}})
            text = "failed" if 'codex-fixture-mutate-fail' in text else "fast"
        if text == "approve":
            send({"id": f"approval-{tid}", "method": "item/commandExecution/requestApproval",
                  "params": {**scope, "itemId": "command", "command": "fixture"}})
        if text.startswith('{"request_id"') and json.loads(text).get('task') == 'wait for a message':
            text = "wait"  # ``turn/steer`` ends this turn
        if text.startswith('{"request_id"'):
            if json.loads(text).get('task') in {'usage answer', 'usage fail'}:
                event("thread/tokenUsage/updated", {**scope, "tokenUsage": {
                    "total": {"totalTokens": 120, "inputTokens": 100,
                              "outputTokens": 20, "cachedInputTokens": 40},
                    "last": {"totalTokens": 120, "inputTokens": 100,
                             "outputTokens": 20, "cachedInputTokens": 40},
                }})
            if json.loads(text).get('task') == 'prepare change':
                asyncio.run(application_tool(threads[tid]['config']['mcp_servers']['screph']))
            event("item/agentMessage/delta", {**scope, "itemId": "message", "delta": "Native answer"})
            event("item/completed", {**scope, "item": {"id": "message", "type": "agentMessage", "text": "Native answer"}})
            text = "failed" if json.loads(text).get('task') == 'usage fail' else "fast"
        if text in {"fast", "failed"}:
            turn["status"] = "failed" if text == "failed" else "completed"
            event("turn/completed", {"threadId": tid, "turn": turn})
        result = {"turn": turn}
    elif method == "turn/steer":
        tid = params["threadId"]
        turn = next(t for t in threads[tid]["turns"] if t["id"] == params["expectedTurnId"])
        if turn["status"] != "inProgress":
            send({"id": packet["id"], "error": {"code": -32600, "message": "no active turn to steer"}})
            continue
        turn["status"] = "completed"
        after = [("item/completed", {"threadId": tid, "turnId": turn["id"], "item": {
                     "id": "added", "type": "userMessage", "content": params["input"]}}),
                 ("item/completed", {"threadId": tid, "turnId": turn["id"], "item": {
                     "id": "message", "type": "agentMessage", "text": "Answer to: " + params["input"][0]["text"]}}),
                 ("turn/completed", {"threadId": tid, "turn": turn})]
        result = {"turnId": turn["id"]}
    elif method == "turn/interrupt":
        tid = params["threadId"]
        turn = next(t for t in threads[tid]["turns"] if t["id"] == params["turnId"])
        turn["status"] = "interrupted"
        event("turn/completed", {"threadId": tid, "turn": turn})
    elif method == "thread/backgroundTerminals/list":
        result = {"data": [{"processId": "writer"}] if threads[params["threadId"]]["background"] else [],
                  "nextCursor": None}
    elif method == "thread/unsubscribe":
        result = {"status": "unsubscribed"}
    elif method == "command/exec" and params.get("command") == ["fixture-deferred-command"]:
        pending_commands.append(packet["id"])
        continue
    elif method == "fixture/completeCommands":
        for request_id in pending_commands:
            send({"id": request_id, "result": {"exitCode": 0, "stdout": "", "stderr": ""}})
        pending_commands.clear()
    elif method == "fixture/background":
        threads[params["threadId"]]["background"] = params["active"]
    elif method == "fixture/flood":
        for _ in range(params["count"]):
            event("item/agentMessage/delta", {"threadId": params["threadId"], "delta": "x"})
    elif method == "fixture/inspect":
        result = {"requests": requests, "answers": answers, "threads": threads}
    send({"id": packet["id"], "result": result})
    for name, details in after:
        event(name, details)
