"""Explicit completion of an agent-authored program inside a unique lab project."""

import hashlib
import json
from pathlib import Path
from uuid import uuid4


class AgentCodeSubmission:
    def __init__(self, project: Path, *, script_name="find_object.py"):
        self.project = project
        if script_name not in {"find_object.py", "main.py"}:
            raise ValueError("Unsupported test program entrypoint")
        self.script = project / script_name
        self.receipt = project / "agent-submission.json"
        self.request_id = str(uuid4())
        self.digest = ""

    def prepare(self):
        (self.project / "agent-request.json").write_text(json.dumps({
            "format": "screph.test-lab-agent-request.v1", "request_id": self.request_id,
            "task": "AGENT_TASK.md", "contract": "TEST_CONTRACT.md",
            "script": self.script.name, "submission": self.receipt.name,
        }, indent=2) + "\n", encoding="utf-8")

    def ready(self):
        if not self.receipt.exists():
            return False
        if self.receipt.stat().st_size > 8192:
            raise ValueError("Agent submission receipt is too large")
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        if (receipt.get("format") != "screph.test-lab-agent-submission.v1"
                or receipt.get("request_id") != self.request_id
                or receipt.get("script") != self.script.name):
            raise ValueError("Agent submission does not belong to this program request")
        if not self.script.is_file() or self.script.is_symlink() or self.script.stat().st_size > 1024*1024:
            raise ValueError("Agent program must be a local Python file of at most 1 MiB")
        content = self.script.read_bytes()
        digest = "sha256:" + hashlib.sha256(content).hexdigest()
        if receipt.get("sha256") != digest:
            raise ValueError("Agent program changed after submission")
        compile(content, str(self.script), "exec")
        self.digest = digest
        return True
