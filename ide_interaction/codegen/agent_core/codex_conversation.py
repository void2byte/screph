"""Code-owned binding to persistent native Codex history."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from project_core.locking import AdvisoryFileLock
from runtime.agent_hosts.codex.errors import CodexError
from ..editor_documents.file_io import atomic_write_editor_file


class CodexConversationBinding:
    def __init__(self, persistence_dir: Path, conversation_id: str):
        identity = str(UUID(conversation_id))
        self.path = Path(persistence_dir) / "codex" / (identity + ".json")
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def lock(self):
        return AdvisoryFileLock(self.path.with_suffix(".lock"), timeout_seconds=0)

    def read(self):
        if not self.path.exists():
            return {"schema": "screph.codegen.codex.conversation.v1", "native_thread_id": "",
                    "scope": "", "has_images": False, "last_outcome": ""}
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if (not isinstance(payload, dict)
                or payload.get("schema") != "screph.codegen.codex.conversation.v1"
                or not isinstance(payload.get("native_thread_id"), str)
                or not isinstance(payload.get("scope"), str)
                or type(payload.get("has_images")) is not bool):
            raise CodexError("Invalid saved Codex conversation", code="invalid_conversation")
        return payload

    def write(self, payload):
        atomic_write_editor_file(self.path, json.dumps(payload, ensure_ascii=False, indent=2))
