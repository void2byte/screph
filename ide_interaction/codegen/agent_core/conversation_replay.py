"""Strict reader for persisted Screph/OpenHands conversation diagnostics."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..session_runtime import (
    conversation_id_for_session,
    ensure_current_process_codegen_session,
)


TURN_ARTIFACT_SCHEMA = "screph.codegen.agent.turn.v1"
MAX_TURN_ARTIFACT_BYTES = 2 * 1024 * 1024


class ConversationReplayError(RuntimeError):
    """Persisted diagnostics exist but violate the current replay contract."""


@dataclass(frozen=True)
class CodegenConversationIdentity:
    session_id: str
    conversation_id: str
    persistence_dir: Path
    backend: str = "openhands"
    profile_id: str = ""
    workspace_root: Path | None = None
    account_scope: str = ""

    @property
    def observability_dir(self) -> Path:
        return (
            self.persistence_dir
            / "screph_observability"
            / self.conversation_id
        )


@dataclass(frozen=True)
class CodegenConversationTurn:
    path: Path
    payload: Mapping[str, Any]


def current_codegen_conversation_identity(*, settings_manager=None, backend: str = "", workspace_root: Path | None = None) -> CodegenConversationIdentity:
    from llm.core.codegen_selection import resolve_codegen_backend
    from llm.core.adapters.codegen import get_codegen_status
    profile_id = ""
    account_scope = ""
    if settings_manager is not None:
        backend = resolve_codegen_backend(settings_manager, backend)
        status = get_codegen_status(settings_manager=settings_manager,
            discover_models=False, preferred_backend=backend)
        profile_id = str(status.get("profile_id") or "")
        if backend == "codex":
            from hashlib import sha256
            from runtime.agent_hosts.codex.account_profile import selected_account_profile
            from runtime.agent_hosts.codex.settings import selected_source
            source = selected_source(settings_manager)
            if source == "opencodex":
                from runtime.agent_hosts.opencodex.client import OpenCodexConnection
                connection = OpenCodexConnection(settings_manager)
                _key, revision = connection.credential()
                account_scope = sha256(json.dumps([source, connection.base_url, revision, connection.managed]).encode()).hexdigest()
            else:
                account_scope = sha256(str(selected_account_profile(settings_manager).home).encode()).hexdigest()
    else:
        backend = backend or "openhands"
    session = ensure_current_process_codegen_session()
    return CodegenConversationIdentity(
        session_id=session.session_id,
        conversation_id=conversation_id_for_session(session.session_id, backend=backend, profile_id=profile_id, workspace_root=workspace_root),
        persistence_dir=session.conversations_dir,
        backend=backend,
        profile_id=profile_id,
        workspace_root=workspace_root,
        account_scope=account_scope,
    )


def load_codegen_conversation_turns(
    identity: CodegenConversationIdentity,
    *,
    limit: int = 50,
) -> tuple[CodegenConversationTurn, ...]:
    bounded_limit = int(limit)
    if bounded_limit < 1 or bounded_limit > 500:
        raise ValueError("conversation replay limit must be in [1, 500]")

    root = identity.observability_dir
    if not root.exists():
        return ()
    if not root.is_dir():
        raise ConversationReplayError(
            f"Conversation observability path is not a directory: {root}"
        )
    resolved_root = root.resolve()
    try:
        candidates = sorted(
            root.glob("*.json"),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
    except OSError as exc:
        raise ConversationReplayError(
            f"Cannot enumerate conversation artifacts: {root}"
        ) from exc
    turns: list[CodegenConversationTurn] = []
    for path in candidates[-bounded_limit:]:
        try:
            resolved_path = path.resolve(strict=True)
            resolved_path.relative_to(resolved_root)
        except Exception as exc:
            raise ConversationReplayError(
                f"Conversation artifact escapes diagnostics root: {path}"
            ) from exc
        if not resolved_path.is_file():
            raise ConversationReplayError(
                f"Conversation artifact is not a file: {resolved_path}"
            )
        size = resolved_path.stat().st_size
        if size > MAX_TURN_ARTIFACT_BYTES:
            raise ConversationReplayError(
                f"Conversation artifact exceeds {MAX_TURN_ARTIFACT_BYTES} bytes: "
                f"{resolved_path}"
            )
        try:
            payload = json.loads(resolved_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ConversationReplayError(
                f"Conversation artifact is not valid UTF-8 JSON: {resolved_path}"
            ) from exc
        if not isinstance(payload, dict):
            raise ConversationReplayError(
                f"Conversation artifact root must be an object: {resolved_path}"
            )
        if payload.get("schema") != TURN_ARTIFACT_SCHEMA:
            raise ConversationReplayError(
                f"Unsupported conversation artifact schema: {resolved_path}"
            )
        if str(payload.get("conversation_id") or "") != identity.conversation_id:
            raise ConversationReplayError(
                f"Conversation artifact identity mismatch: {resolved_path}"
            )
        turn_id = str(payload.get("turn_id") or "").strip()
        if not turn_id or turn_id != resolved_path.stem:
            raise ConversationReplayError(
                f"Conversation artifact turn identity mismatch: {resolved_path}"
            )
        for collection_name in ("steps", "timeline", "workspace_changes"):
            if not isinstance(payload.get(collection_name), list):
                raise ConversationReplayError(
                    f"Conversation artifact {collection_name} must be a list: "
                    f"{resolved_path}"
                )
        turns.append(
            CodegenConversationTurn(
                path=resolved_path,
                payload=dict(payload),
            )
        )
    return tuple(turns)


__all__ = [
    "CodegenConversationIdentity",
    "CodegenConversationTurn",
    "ConversationReplayError",
    "current_codegen_conversation_identity",
    "load_codegen_conversation_turns",
]
