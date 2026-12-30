"""Atomic backend bindings alongside the existing per-chat application audit."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import contextmanager
import json

from project_core.locking import AdvisoryFileLock
from utils.file_publication import write_text_atomic

from ..backends.contracts import BackendRunContext
from ..chat.transient_images import is_message_picture


class ConversationProjectChangedError(ValueError):
    code = "conversation_scope_changed"


class ConversationStore:
    def __init__(self, workspace):
        self.workspace = workspace
        self.path = workspace.paths.session_json.with_name("backend.json")

    def read(self) -> dict:
        if not self.path.exists():
            return {"schema_version": 1, "backend_id": "custom", "model_id": "", "profile_id": "", "native_thread_id": "", "scope": "", "native_has_images": False, "native_images_sent": False}
        if self.path.stat().st_size > 8192:
            raise ValueError("Conversation binding is too large")
        row = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(row, dict):
            raise ValueError("Invalid conversation backend binding")
        row.setdefault("profile_id", "")
        row.setdefault("project_path", "")
        row.setdefault("scope_project_path", row["project_path"])
        if row.get("execution_surface", "") not in {"", "embedded", "codex_desktop"}:
            raise ValueError("Invalid conversation execution surface")
        # Untracked native history is unknown, never assumed to be text-only.
        row.setdefault("native_has_images", None if row.get("native_thread_id") else False)
        # Every one of them came with a message: sending it has allowed them for this dialogue.
        row.setdefault("native_images_sent", False)
        # "external" names a connected agent: no backend of this program can run such a conversation.
        external = ("conversation_id", "agent", "client_session") if row.get("backend_id") == "external" else ()
        if (row.get("schema_version") != 1 or row.get("backend_id") not in {"custom", "codex", "openhands", "external"}
                or (row["native_has_images"] is not None and type(row["native_has_images"]) is not bool)
                or type(row["native_images_sent"]) is not bool
                or not all(isinstance(row.get(key), str) and len(row[key]) <= 512
                           for key in ("model_id", "profile_id", "native_thread_id", "scope", "project_path",
                                       "scope_project_path", *external))
                or not isinstance(row.setdefault("chat", {}), dict)):
            raise ValueError("Invalid conversation backend binding")
        return row

    def write(self, row):
        self.workspace.ensure_session()
        write_text_atomic(self.path, json.dumps(row, ensure_ascii=False, indent=2), overwrite=True)

    def select(self, backend_id: str, model_id: str = "", *, profile_id: str = ""):
        if backend_id not in {"custom", "codex", "openhands"}:
            raise ValueError("Unsupported agent backend")
        with self.lock():
            row = self.read()
            if row["backend_id"] == "external":
                raise ValueError("The conversation belongs to a connected agent")
            if row["backend_id"] != backend_id and (row["native_thread_id"] or self.workspace.load_messages(limit=1)):
                raise ValueError("Start a new conversation to change its agent backend")
            if (row["backend_id"] == "openhands" and row["native_thread_id"]
                    and row["profile_id"] != profile_id):
                raise ValueError("Start a new conversation to change its OpenHands connection")
            if row["backend_id"] == "codex" and row["native_thread_id"]:
                old_source, source = row["profile_id"] or "chatgpt", profile_id or "chatgpt"
                if (old_source != source or (source == "opencodex"
                        and row["model_id"].partition("/")[0] != model_id.partition("/")[0])):
                    raise ValueError("Start a new conversation to change its Codex provider")
            self.write({**row, "backend_id": backend_id, "model_id": str(model_id), "profile_id": str(profile_id)})

    def bind_external(self, conversation_id: str, *, agent: str, client_session: str,
                      chat: Mapping[str, str] | None = None):
        """Whose conversation this is; the record of every change stays among its messages.

        ``chat``: the own chat of that agent, see ``ConversationService.remember_chat``. None leaves the known one.
        """
        with self.lock():
            row = self.read()
            self.write({**row, "backend_id": "external", "conversation_id": conversation_id, "agent": agent,
                        "client_session": client_session,
                        "chat": {key: str(value)[:512] for key, value in chat.items()} if chat is not None
                        else row.get("chat", {})})

    @contextmanager
    def lock(self):
        self.workspace.ensure_session()
        with AdvisoryFileLock(self.path.with_suffix(".lock"), timeout_seconds=0):
            yield

    def select_execution_surface(self, surface: str):
        """Pin this conversation's presentation without changing other chats."""
        if surface not in {"embedded", "codex_desktop"}:
            raise ValueError("Invalid conversation execution surface")
        with self.lock():
            self.write({**self.read(), "execution_surface": surface})

    def project_scope_path(self, current_path: str) -> str:
        row = self.read()
        if row.get("native_thread_id"):
            if row.get("project_path") != current_path:
                raise ConversationProjectChangedError("The native conversation belongs to another project")
            return row.get("scope_project_path", current_path)
        return current_path

    def accept_project_save(self, previous_path: str, saved_path: str):
        """Host-only relocation after an exact save receipt, preserving provider scope."""
        with self.lock():
            row = self.read()
            if row.get("native_thread_id") and row.get("project_path") != previous_path:
                raise ConversationProjectChangedError("Conversation project changed before its save receipt")
            self.workspace.accept_project_save(previous_path, saved_path)
            if row.get("native_thread_id"):
                self.write({**row, "project_path": saved_path})

    def bind_native(self, thread_id: str, scope: str, *, images: Sequence[Mapping] = (), project_path: str = ""):
        """``images``: references of those which the native history is about to get."""
        row = self.read()
        if row["native_thread_id"] and (row["native_thread_id"] != thread_id or row["scope"] != scope):
            raise ValueError("The native conversation belongs to another binding")
        sent = row["native_images_sent"]
        if images:
            sent = all(map(is_message_picture, images)) and (sent or row["native_has_images"] is False)
        self.write({**row, "native_thread_id": thread_id, "scope": scope,
                    "project_path": project_path,
                    "scope_project_path": row.get("scope_project_path", project_path) if row["native_thread_id"] else project_path,
                    "native_has_images": True if images else row["native_has_images"], "native_images_sent": sent})

    def execution_context(self):
        row = self.read()
        return BackendRunContext(row["backend_id"], row["model_id"], self, row["profile_id"])
