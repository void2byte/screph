"""Agent history persistence."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from utils.app_paths import get_runtime_file

from .contracts import ActionRequest, ActionResult
from .history_retention import (
    agent_history_lock,
    execute_agent_history_prune,
    preview_agent_history_prune,
)
from .redaction import redact_context_payload

logger = logging.getLogger(__name__)

# The journal of actions for diagnostics. Dialogues have their own rules (``conversations.ageing``).
ACTION_JOURNAL_DAYS = 180
_PRUNE_INTERVAL_SECONDS = 60 * 60
_PRUNE_SCHEDULE_LOCK = threading.Lock()
_LAST_PRUNE_MONOTONIC_BY_PATH: dict[str, float] = {}


def default_history_path() -> Path:
    return get_runtime_file("runtime", "ai_assistant", "history.jsonl")


class AgentHistoryStore:
    """Append-only JSONL history with optional per-project mirror."""

    def __init__(
        self,
        *,
        settings_manager: Any | None = None,
        history_path: str | Path | None = None,
        mirror_project_history: bool | None = None,
        sessions_root: str | Path | None = None,
        auto_save_turn_docs: bool | None = None,
    ) -> None:
        self.settings_manager = settings_manager
        self.history_path = Path(history_path) if history_path else default_history_path()
        self.mirror_project_history = (
            bool(mirror_project_history)
            if mirror_project_history is not None
            else self._get_bool("ai_agent.history.mirror_project_history", True)
        )
        self.sessions_root = Path(sessions_root) if sessions_root else None
        self._active_session_stores = {}
        self.auto_save_turn_docs = (
            bool(auto_save_turn_docs)
            if auto_save_turn_docs is not None
            else self._get_bool("ai_agent.history.auto_save_turn_docs", True)
        )

    def bind_session_store(self, store):
        self._active_session_stores[store.paths] = store

    def release_session_store(self, store):
        if self._active_session_stores.get(store.paths) is store:
            del self._active_session_stores[store.paths]

    def append_action(
        self,
        *,
        phase: str,
        request: ActionRequest,
        result: ActionResult,
    ) -> Path:
        context = _context_payload(request)
        project_path = str(context.get("project_path") or "").strip()
        protected_payload = redact_context_payload(
            {
                "context": context,
                "message": result.message,
                "input_payload": _jsonable_mapping(request.input_payload),
                "preview_payload": _jsonable_mapping(result.preview_payload),
                "output_payload": _jsonable_mapping(result.output_payload),
                "warnings": list(result.warnings),
            }
        )
        persisted = _jsonable_mapping(protected_payload.payload)
        event = {
            "ts": _now_iso(),
            "event": f"action_{phase}",
            "request_id": request.request_id,
            "action_kind": result.kind or request.kind,
            "competence": result.competence,
            "status": result.status.value,
            "message": persisted.get("message", ""),
            "error_code": result.error_code,
            "confirmed": bool(request.confirmed),
            "preview_token_digest": _opaque_token_digest(
                request.preview_token or result.preview_token
            ),
            "context": _jsonable_mapping(persisted.get("context")),
            "input_payload": _jsonable_mapping(
                persisted.get("input_payload")
            ),
            "preview_payload": _jsonable_mapping(
                persisted.get("preview_payload")
            ),
            "output_payload": _jsonable_mapping(
                persisted.get("output_payload")
            ),
            "warnings": list(persisted.get("warnings") or ()),
            "redaction_report": protected_payload.report,
        }
        path = self.append_event(event)
        if self.mirror_project_history and project_path:
            mirror_path = project_history_path(project_path)
            self._append_line(mirror_path, event)
            self._prune_if_due(mirror_path)
        if self.auto_save_turn_docs and _is_completed_action(phase, result):
            self._write_action_turn(request=request, result=result, phase=phase)
        return path

    def _write_action_turn(
        self,
        *,
        request: ActionRequest,
        result: ActionResult,
        phase: str,
    ) -> None:
        from .chat.session_storage import RUNTIME_ACTIONS
        from .chat.workspace_store import AgentWorkspaceStore

        context = _context_payload(request)
        session_id = str(context.get("session_id") or RUNTIME_ACTIONS).strip()
        request_id = str(request.request_id or uuid4().hex).strip()
        compact = {
            "request": {
                "kind": request.kind,
                "confirmed": bool(request.confirmed),
                "preview_token_digest": _opaque_token_digest(
                    request.preview_token
                ),
                "input_payload": _jsonable_mapping(request.input_payload),
            },
            "result": {
                "kind": result.kind,
                "competence": result.competence,
                "status": result.status.value,
                "message": result.message,
                "error_code": result.error_code,
                "preview_token_digest": _opaque_token_digest(
                    result.preview_token
                ),
                "preview_payload": _jsonable_mapping(result.preview_payload),
                "output_payload": _jsonable_mapping(result.output_payload),
                "warnings": list(result.warnings),
            },
        }
        redacted = redact_context_payload({"context": context, **compact})
        store = AgentWorkspaceStore(
            sessions_root=self.sessions_root,
            session_id=session_id,
            mirror_project_history=self.mirror_project_history,
        )
        # Request IDs are opaque correlation values (tool calls include ':').
        # Derive a bounded portable directory name without losing the original
        # identity in the event/metadata or merging different phases.
        turn_key = json.dumps([phase, request_id], ensure_ascii=False)
        turn_id = "action_" + hashlib.sha256(turn_key.encode("utf-8")).hexdigest()
        store = self._active_session_stores.get(store.paths, store)
        store.publish_turn_documents(
            turn_id=turn_id,
            title=f"{phase.title()}: {result.kind or request.kind}",
            summary=result.message or f"{result.kind or request.kind}: {result.status.value}",
            status=result.status.value,
            context_snapshot=_jsonable_mapping(redacted.payload.get("context", {})),
            action_plan={
                "request": _jsonable_mapping(redacted.payload.get("request", {})),
                "result": _jsonable_mapping(redacted.payload.get("result", {})),
            },
            execution_events=(
                {
                    "event": f"action_{phase}",
                    "request_id": request_id,
                    "action_kind": result.kind or request.kind,
                    "status": result.status.value,
                },
            ),
            redaction_report=redacted.report,
            metadata={
                "phase": phase,
                "request_id": request_id,
                "source": "agent_runtime_history",
            },
        )

    def append_event(self, event: dict[str, Any]) -> Path:
        normalized = dict(event or {})
        normalized.setdefault("ts", _now_iso())
        self._append_line(self.history_path, normalized)
        self._prune_if_due(self.history_path)
        return self.history_path

    def load_recent(self, limit: int = 50) -> list[dict[str, Any]]:
        return load_recent_history(self.history_path, limit=limit)

    def _append_line(self, path: Path, event: dict[str, Any]) -> None:
        with agent_history_lock(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(event, ensure_ascii=False, default=str)
                    + "\n"
                )

    def _prune_if_due(self, path: Path) -> None:
        """Amortize retention scans instead of rereading JSONL after every event."""

        key = str(path.resolve(strict=False))
        now = time.monotonic()
        with _PRUNE_SCHEDULE_LOCK:
            previous = _LAST_PRUNE_MONOTONIC_BY_PATH.get(key)
            if previous is None:
                _LAST_PRUNE_MONOTONIC_BY_PATH[key] = now
                return
            if now - previous < _PRUNE_INTERVAL_SECONDS:
                return
            _LAST_PRUNE_MONOTONIC_BY_PATH[key] = now
        self._prune(path)

    def _prune(self, path: Path) -> None:
        try:
            plan = preview_agent_history_prune(
                path,
                max_age_days=ACTION_JOURNAL_DAYS,
                minimum_retained=0,
            )
            if plan.candidate_count:
                execute_agent_history_prune(plan, path)
        except Exception:
            logger.exception("agent.history.prune_failed path=%s", path)

    def _get_bool(self, key: str, default: bool) -> bool:
        if self.settings_manager is None:
            return default
        return bool(self.settings_manager.get_setting(key, default, expected_type=bool))


def project_history_path(project_path: str | Path) -> Path:
    raw_path = Path(project_path).expanduser()
    project_dir = raw_path if raw_path.is_dir() else raw_path.parent
    if not str(project_dir):
        raise ValueError("Agent project history requires a project path")
    return project_dir / ".screph_ai_assistant" / "history.jsonl"


def load_recent_history(path: str | Path, *, limit: int = 50) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    count = max(1, int(limit))
    rows = []
    for offset, raw in _reverse_jsonl_lines(target):
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            logger.error("agent.history.invalid_jsonl path=%s byte_offset=%s", target, offset)
            continue
        if isinstance(payload, dict):
            rows.append(payload)
            if len(rows) == count:
                break
    return rows


def _reverse_jsonl_lines(path: Path):
    """Read from the end; stop I/O once the caller has enough valid records.

    UTF-8 is decoded only after a complete JSONL record is assembled. Fragments
    keep a large individual record linear rather than repeatedly copying it.
    """
    with path.open("rb") as stream:
        position = stream.seek(0, 2)
        fragments = []
        while position:
            size = min(position, 64 * 1024)
            position -= size
            stream.seek(position)
            block = stream.read(size)
            end = len(block)
            while True:
                newline = block.rfind(b"\n", 0, end)
                if newline < 0:
                    fragments.append(block[:end])
                    break
                yield position + newline + 1, block[newline + 1:end] + b"".join(reversed(fragments))
                fragments.clear()
                end = newline
        if fragments:
            yield 0, b"".join(reversed(fragments))


def _context_payload(request: ActionRequest) -> dict[str, Any]:
    context = request.context
    if context is None:
        return {}
    return {
        "source": context.source,
        "competence": context.competence,
        "subject_type": context.subject_type,
        "subject_id": context.subject_id,
        "project_path": context.project_path,
        "session_id": context.session_id,
        "metadata": _jsonable_mapping(context.metadata),
    }


def _jsonable_mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        try:
            value = dict(value or {})
        except Exception:
            return {}
    try:
        json.dumps(value, ensure_ascii=False, default=str)
        return dict(value)
    except Exception:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _opaque_token_digest(value: object) -> str:
    token = str(value or "").strip()
    if not token:
        return ""
    return f"sha256:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_completed_action(phase: str, result: ActionResult) -> bool:
    return str(phase or "").strip() in {"apply", "revert"} and result.status.value == "applied"


def _parse_ts(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
