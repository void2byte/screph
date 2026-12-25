"""Offline stdio peer for coding lifecycle/approval tests, without any LLM."""
import json
import os
import subprocess
import sys
from pathlib import Path

mode = os.environ.get("SCREPH_CODING_FIXTURE_MODE", "complete")
log = Path(os.environ["SCREPH_CODING_FIXTURE_LOG"])
scope = {"threadId": "coding-thread", "turnId": "coding-turn"}

def send(value):
    print(json.dumps(value), flush=True)

def event(method, params):
    send({"method": method, "params": params})

def complete():
    event("item/completed", {**scope, "item": {"id": "file", "type": "fileChange", "changes": [{"path": "main.py"}]}})
    event("thread/tokenUsage/updated", {**scope, "tokenUsage": {"total": {"inputTokens": 20, "outputTokens": 10, "totalTokens": 30}}})
    event("item/completed", {**scope, "item": {"id": "answer", "type": "agentMessage", "phase": "final_answer", "text": "Done"}})
    event("turn/completed", {"threadId": scope["threadId"], "turn": {"id": scope["turnId"], "status": "completed"}})

for line in sys.stdin:
    message = json.loads(line)
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(message) + "\n")
    if "method" not in message:
        assert message["id"] == 555
        assert "error" in message or message["result"]["decision"] == "decline"
        # A declined command need not finish the native turn. The owner must
        # interrupt it rather than allow the model to try another command.
        continue
    if "id" not in message:
        continue
    method, params = message["method"], message.get("params", {})
    result = {}
    if method == "thread/start":
        if mode == "starting_wait":
            continue
        assert (params["sandbox"], params["approvalPolicy"]) in {
            ("workspace-write", "on-request"), ("danger-full-access", "never")}
        sandbox_type = "dangerFullAccess" if params["sandbox"] == "danger-full-access" else "workspaceWrite"
        approval_policy = params["approvalPolicy"]
        assert params["allowProviderModelFallback"] is False
        result = {"thread": {"id": scope["threadId"]}, "model": params["model"],
                  "sandbox": {"type": "readOnly" if mode == "readonly" else sandbox_type}}
    elif method == "command/exec":
        assert params["sandboxPolicy"]["type"] == sandbox_type
        if mode == "workspace_denied":
            result = {"exitCode": 1, "stdout": "", "stderr": "fixture access denied"}
        else:
            command = subprocess.run(params["command"], cwd=params["cwd"], capture_output=True,
                                     text=True, timeout=10)
            result = {"exitCode": command.returncode, "stdout": command.stdout, "stderr": command.stderr}
    elif method == "turn/start":
        assert params["sandboxPolicy"]["type"] == sandbox_type and params["approvalPolicy"] == approval_policy
        result = {"turn": {"id": scope["turnId"], "status": "inProgress"}}
    elif method == "thread/backgroundTerminals/list":
        result = {"data": [], "nextCursor": None}
    elif method == "turn/interrupt":
        assert params == scope
    send({"id": message["id"], "result": result})
    if method == "turn/start":
        # Wrong-thread completions must not terminate the owned turn.
        event("turn/completed", {"threadId": "foreign", "turn": {"id": "foreign", "status": "completed"}})
        if mode == "complete":
            complete()
        elif mode == "approval":
            send({"id": 555, "method": "item/commandExecution/requestApproval", "params": {**scope, "itemId": "command", "command": "fixture command"}})
    elif method == "turn/interrupt":
        event("turn/completed", {"threadId": scope["threadId"], "turn": {"id": scope["turnId"], "status": "interrupted"}})
