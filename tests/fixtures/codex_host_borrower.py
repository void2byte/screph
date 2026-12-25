"""Credentials arrive on stdin, not process command line or disk."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from runtime.agent_hosts.codex.client import CodexClient
from runtime.agent_hosts.codex.ipc import RemoteHost

host = RemoteHost(**json.load(sys.stdin))
with CodexClient(host, "agent") as client:
    thread = client.request("thread/start", {"model": "fixture", "cwd": str(Path.cwd())})["thread"]["id"]
    client.request("turn/start", {"threadId": thread, "input": [{"type": "text", "text": "fast"}]})
    result = {"pid": client.pid, "closed": client.close()}
print(json.dumps(result))
