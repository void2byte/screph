"""Owned Code history index; native storage remains in the original session."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import time
from uuid import UUID, uuid4

from project_core.locking import AdvisoryFileLock
from utils.app_paths import get_runtime_file
from ..editor_documents.file_io import atomic_write_editor_file
from ..session_runtime import get_codegen_sessions_root


class CodegenConversationHistory:
    def __init__(self, scope):
        self.scope = scope
        workspace = os.path.normcase(str(Path(scope.workspace_root).resolve())) if scope.workspace_root else ""
        self.scope_key = sha256(json.dumps([workspace, scope.backend, scope.profile_id, scope.account_scope]).encode()).hexdigest()
        self.root = get_runtime_file("runtime", "codegen", "chat_history", self.scope_key)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "index.json"

    def _read(self):
        if not self.path.exists():
            return {"schema": "screph.codegen.chat_index.v1", "scope": self.scope_key,
                    "selected": "", "chats": []}
        if self.path.stat().st_size > 256 * 1024:
            raise ValueError("Code chat index exceeds its limit.")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("schema") != "screph.codegen.chat_index.v1"
                or data.get("scope") != self.scope_key or not isinstance(data.get("selected"), str)
                or not isinstance(data.get("chats"), list)
                or len(data["chats"]) > 256):
            raise ValueError("Invalid Code chat index.")
        identities = set()
        for row in data["chats"]:
            if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                    or not isinstance(row.get("persistence_dir"), str)
                    or str(UUID(row["id"])) != row["id"] or row["id"] in identities):
                raise ValueError("Invalid Code chat identity.")
            identities.add(row["id"])
            self._persistence(row["persistence_dir"])
            if not isinstance(row.get("title"), str) or len(row["title"]) > 160:
                raise ValueError("Invalid Code chat title.")
            if (type(row.get("updated_at")) not in {int, float}
                    or not math.isfinite(row["updated_at"]) or row["updated_at"] < 0):
                raise ValueError("Invalid Code chat timestamp.")
        if data.get("selected") and data["selected"] not in identities:
            raise ValueError("Selected Code chat is outside this index.")
        return data

    @staticmethod
    def _persistence(raw):
        if not isinstance(raw, str) or not raw or len(raw) > 4096 or not Path(raw).is_absolute():
            raise ValueError("Invalid native Code history path.")
        path = Path(raw).resolve()
        root = get_codegen_sessions_root().resolve()
        if not path.is_relative_to(root) or path.name != "conversations" or path.parent.parent != root:
            raise ValueError("Native Code history must belong to a Code session.")
        return path

    def _write(self, data):
        atomic_write_editor_file(self.path, json.dumps(data, ensure_ascii=False, indent=2))

    def rows(self):
        return sorted(self._read()["chats"], key=lambda row: row["updated_at"], reverse=True)

    def ensure_selected(self):
        with AdvisoryFileLock(self.path.with_suffix(".lock"), timeout_seconds=0):
            data = self._read()
            if not data["selected"]:
                row = self._new_row(str(uuid4()))
                data["chats"].append(row)
                data["selected"] = row["id"]
                self._write(data)
            return self._identity(data, data["selected"])

    def _new_row(self, identity):
        return {"id": str(UUID(identity)), "persistence_dir": str(self._persistence(str(self.scope.persistence_dir))),
                "title": "", "updated_at": time.time()}

    def new(self):
        with AdvisoryFileLock(self.path.with_suffix(".lock"), timeout_seconds=0):
            data = self._read()
            if len(data["chats"]) >= 256:
                raise ValueError("The Code chat history has reached its limit.")
            row = self._new_row(str(uuid4()))
            data["chats"].append(row)
            data["selected"] = row["id"]
            self._write(data)
            return self._identity(data, row["id"])

    def _identity(self, data, conversation_id):
        row = next((row for row in data["chats"] if row["id"] == conversation_id), None)
        if row is None:
            raise ValueError("Code chat belongs to another workspace or connection.")
        return replace(self.scope, conversation_id=row["id"], persistence_dir=self._persistence(row["persistence_dir"]))

    def identity(self, conversation_id):
        return self._identity(self._read(), conversation_id)

    def select(self, conversation_id):
        with AdvisoryFileLock(self.path.with_suffix(".lock"), timeout_seconds=0):
            data = self._read()
            identity = self._identity(data, conversation_id)
            data["selected"] = identity.conversation_id
            self._write(data)
            return identity

    def save_transcript(self, conversation_id, payload):
        self.identity(conversation_id)
        if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
            raise ValueError("Invalid Code transcript.")
        try:
            encoded = json.dumps({"schema": "screph.codegen.chat_transcript.v1", "id": conversation_id,
                                  "scope": self.scope_key, "transcript": payload}, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("Code transcript contains unsupported data.") from exc
        if len(encoded.encode("utf-8")) > 2 * 1024 * 1024:
            raise ValueError("Code transcript exceeds its storage limit.")
        atomic_write_editor_file(self.root / (conversation_id + ".json"), encoded)
        title = next((" ".join(str(row.get("content", "")).split())[:160] for row in payload.get("messages", [])
                      if row.get("role") == "user"), "")
        with AdvisoryFileLock(self.path.with_suffix(".lock"), timeout_seconds=0):
            data = self._read()
            row = next(row for row in data["chats"] if row["id"] == conversation_id)
            row.update(title=title, updated_at=time.time())
            self._write(data)

    def transcript(self, conversation_id):
        self.identity(conversation_id)
        path = self.root / (conversation_id + ".json")
        if not path.exists():
            return {"messages": [], "events": []}
        if path.stat().st_size > 2 * 1024 * 1024 or not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Invalid stored Code transcript.")
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("schema") != "screph.codegen.chat_transcript.v1" or data.get("id") != conversation_id
                or data.get("scope") != self.scope_key or not isinstance(data.get("transcript"), dict)):
            raise ValueError("Stored Code transcript identity mismatch.")
        return data["transcript"]
