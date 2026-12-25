"""Session-scoped workspace persistence for the agent."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import tempfile
import threading
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from utils.app_paths import get_runtime_file
from utils.file_publication import publish_staged_file, write_text_atomic

from .contracts import (
    AgentActionRecord,
    AgentArtifactRef,
    AgentChatMessage,
    AgentStoredAttachment,
    AgentTimelineEvent,
)
from .session_storage import archived_rows, dialogue_folders, is_archived
from ..redaction import RedactionPolicy, redact_context_payload

logger = logging.getLogger(__name__)
_MAX_JSONL_RECORD_BYTES = 8 * 1024 * 1024
_ARCHIVED_SEARCH_CHARS = 200_000
# List rows of unchanged session indexes, by index file: (mtime_ns, size) and the row.
_SESSION_LIST_ROWS: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


class _MessageWriter:
    """Threads of this program wait here; the lock file keeps other programs out."""

    def __init__(self) -> None:
        self.thread = threading.RLock()
        self.depth = 0


_MESSAGE_WRITERS: defaultdict[str, _MessageWriter] = defaultdict(_MessageWriter)


def default_sessions_root() -> Path:
    return get_runtime_file("runtime", "ai_assistant", "sessions")


@dataclass(frozen=True)
class AgentSessionPaths:
    root: Path
    session_id: str

    def __post_init__(self) -> None:
        _validate_workspace_component(self.session_id, label="session_id")

    @property
    def session_dir(self) -> Path:
        return self.root / self.session_id

    @property
    def session_json(self) -> Path:
        return self.session_dir / "session.json"

    @property
    def session_index_json(self) -> Path:
        return self.session_dir / "session_index.json"

    @property
    def messages_jsonl(self) -> Path:
        return self.session_dir / "messages.jsonl"

    @property
    def timeline_jsonl(self) -> Path:
        return self.session_dir / "timeline.jsonl"

    @property
    def actions_jsonl(self) -> Path:
        return self.session_dir / "actions.jsonl"

    @property
    def context_snapshots_dir(self) -> Path:
        return self.session_dir / "context_snapshots"

    @property
    def turns_dir(self) -> Path:
        return self.session_dir / "turns"

    def turn_dir(self, turn_id: str) -> Path:
        _validate_workspace_component(turn_id, label="turn_id")
        return self.turns_dir / turn_id

    @property
    def decisions_jsonl(self) -> Path:
        return self.session_dir / "decisions.jsonl"

    @property
    def decisions_md(self) -> Path:
        return self.session_dir / "decisions.md"

    @property
    def summaries_dir(self) -> Path:
        return self.session_dir / "summaries"

    @property
    def session_summary_json(self) -> Path:
        return self.summaries_dir / "session_summary.json"

    @property
    def session_summary_md(self) -> Path:
        return self.summaries_dir / "session_summary.md"

    @property
    def attachments_dir(self) -> Path:
        return self.session_dir / "attachments"

    @property
    def attachments_index_jsonl(self) -> Path:
        return self.attachments_dir / "attachments.jsonl"

    @property
    def attachment_files_dir(self) -> Path:
        return self.attachments_dir / "files"

    @property
    def attachment_thumbnails_dir(self) -> Path:
        return self.attachments_dir / "thumbnails"


@dataclass(frozen=True)
class AgentProjectMirrorPaths:
    project_path: Path
    project_dir: Path

    @property
    def mirror_dir(self) -> Path:
        return self.project_dir / ".screph_ai_assistant"

    @property
    def project_ref_json(self) -> Path:
        return self.mirror_dir / "project_ref.json"

    @property
    def mirror_index_json(self) -> Path:
        return self.mirror_dir / "mirror_index.json"

    @property
    def messages_mirror_jsonl(self) -> Path:
        return self.mirror_dir / "messages.mirror.jsonl"

    @property
    def timeline_mirror_jsonl(self) -> Path:
        return self.mirror_dir / "timeline.mirror.jsonl"

    @property
    def actions_mirror_jsonl(self) -> Path:
        return self.mirror_dir / "actions.mirror.jsonl"


class AgentWorkspaceStore:
    """Append-only per-session message and timeline store."""

    def __init__(
        self,
        *,
        sessions_root: str | Path | None = None,
        session_id: str | None = None,
        mirror_project_history: bool = True,
    ) -> None:
        self.sessions_root = Path(sessions_root) if sessions_root else default_sessions_root()
        self.session_id = _new_session_id() if session_id is None else session_id
        self.mirror_project_history = bool(mirror_project_history)
        self.paths = AgentSessionPaths(
            root=self.sessions_root,
            session_id=self.session_id,
        )
        self._index_refresh_depth = 0
        self._index_refresh_pending = False
        self.background_publication = None
        self._artifact_streams = {}
        self._last_task_memory = None

    def ensure_session(self, metadata: dict[str, Any] | None = None) -> Path:
        path = self.paths.session_json
        if path.exists():
            return path
        if is_archived(self.sessions_root, self.session_id):
            # A new folder beside the archive would split the dialogue in two.
            raise ValueError("agent.session_archived")
        payload = {
            "schema_version": 1,
            "session_id": self.session_id,
            "created_at": _now_iso(),
            "metadata": _jsonable_mapping(metadata),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            write_text_atomic(
                path,
                json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            )
        except FileExistsError:
            # Another store already published the complete session metadata.
            pass
        self._refresh_session_index_safe()
        return path

    def append_message(
        self,
        *,
        role: str,
        content: str,
        kind: str = "message",
        metadata: dict[str, Any] | None = None,
        message_id: str = "",
        log: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """``log`` is the numbered record of a message to or from an agent (ADR-051)."""
        self.ensure_session()
        message = AgentChatMessage(
            id=message_id or f"msg_{uuid4().hex}",
            session_id=self.session_id,
            role=str(role or ""),
            content=str(content or ""),
            kind=str(kind or "message"),
            metadata=_jsonable_mapping(metadata),
            created_at=_now_iso(),
        ).as_dict()
        if log is not None:
            message["log"] = dict(log)
        with self.writing_messages():
            self._append_audit_line("message", self.paths.messages_jsonl, message)
        self._append_project_mirror_line("messages", message)
        self._refresh_session_index_safe()
        return message

    def append_delivery(self, log: Mapping[str, Any]) -> None:
        """Record what happened to messages. It is not a message and is not shown as one."""
        self.ensure_session()
        with self.writing_messages():
            _append_line(self.paths.messages_jsonl,
                         {"schema_version": 1, "log": dict(log), "created_at": _now_iso()})

    @contextmanager
    def writing_messages(self) -> Iterator[None]:
        """The only way to write messages: two appends at once would overwrite each other."""
        from project_core.locking import AdvisoryFileLock

        path = self.paths.messages_jsonl.absolute()
        writer = _MESSAGE_WRITERS[str(path)]
        with writer.thread:
            outermost = writer.depth == 0
            writer.depth += 1
            try:
                if outermost:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with AdvisoryFileLock(path.with_suffix(".lock"), timeout_seconds=5):
                        yield
                else:
                    yield
            finally:
                writer.depth -= 1

    def accept_project_save(self, previous_path: str, saved_path: str) -> None:
        """Move the history index scope after the host accepted an exact save."""
        from project_core.locking import AdvisoryFileLock

        self.ensure_session()
        path = self.paths.session_json
        with AdvisoryFileLock(path.with_suffix(".lock"), timeout_seconds=0):
            payload = json.loads(path.read_text(encoding="utf-8"))
            metadata = payload["metadata"]
            if metadata.get("project_path", "") != previous_path:
                raise ValueError("agent.session_project_changed")
            metadata.pop("document", None)  # named the project while it had no file
            payload["metadata"] = {**metadata, "project_path": saved_path}
            write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2),
                              overwrite=True)
        self._refresh_session_index_safe()

    def append_timeline_event(
        self,
        *,
        kind: str,
        surface: str = "",
        competence: str = "agent",
        role_used: str = "agent",
        action_id: str = "",
        message_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.ensure_session()
        event = AgentTimelineEvent(
            id=f"evt_{uuid4().hex}",
            session_id=self.session_id,
            kind=str(kind or ""),
            surface=str(surface or ""),
            competence=str(competence or "agent"),
            role_used=str(role_used or "agent"),
            action_id=str(action_id or ""),
            message_id=str(message_id or ""),
            metadata=_jsonable_mapping(metadata),
            created_at=_now_iso(),
        ).as_dict()
        self._append_audit_line("timeline", self.paths.timeline_jsonl, event)
        self._append_project_mirror_line("timeline", event)
        self._refresh_session_index_safe()
        return event

    def append_action_record(self, record: dict[str, Any]) -> dict[str, Any]:
        self.ensure_session()
        data = _jsonable_mapping(record)
        metadata = _jsonable_mapping(data.get("metadata"))
        for key in ("diagnostics", "warnings"):
            if key in data and key not in metadata:
                metadata[key] = data[key]
        payload = AgentActionRecord(
            id=f"act_{uuid4().hex}",
            session_id=self.session_id,
            action_kind=str(
                data.get("action_kind")
                or data.get("kind")
                or data.get("action_id")
                or ""
            ),
            status=str(data.get("status") or ""),
            competence=str(data.get("competence") or "agent"),
            surface=str(data.get("surface") or ""),
            title=str(data.get("title") or ""),
            summary=str(data.get("summary") or data.get("message") or ""),
            message_id=str(data.get("message_id") or ""),
            user_message_id=str(data.get("user_message_id") or ""),
            error_code=str(data.get("error_code") or ""),
            metadata=metadata,
            created_at=_now_iso(),
        ).as_dict()
        self._append_audit_line("action", self.paths.actions_jsonl, payload)
        self._append_project_mirror_line("actions", payload)
        self._refresh_session_index_safe()
        return payload

    def load_messages(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with _MESSAGE_WRITERS[str(self.paths.messages_jsonl.absolute())].thread:
            return _chat_rows(self.paths.messages_jsonl, limit=limit)

    def load_timeline(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return _tail_jsonl(self.paths.timeline_jsonl, limit=limit)

    def iter_timeline(self) -> Iterable[dict[str, Any]]:
        """Stream retained events for aggregates independent of UI preview limits."""
        if self.paths.timeline_jsonl.exists():
            yield from _iter_jsonl(self.paths.timeline_jsonl)

    def load_actions(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return _tail_jsonl(self.paths.actions_jsonl, limit=limit)

    def load_resolved_actions(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return resolve_workspace_action_records(self.load_actions(limit=limit))

    def load_recoverable_actions(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return recoverable_workspace_action_records(self.load_actions(limit=limit))

    def load_artifact_refs(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return _collect_artifact_refs(self.paths, limit, self._artifact_streams)

    def _append_audit_line(self, source, path, row):
        cached = self._artifact_streams.get(source)
        previous = _stream_stamp(path) if cached else None
        persisted, size = _append_line(path, row)
        if cached and previous == cached[0]:
            stamp = _stream_stamp(path)
            if stamp and stamp[0] == previous[0] and stamp[2] == previous[2] + size:
                cached[1].append(tuple(_artifact_refs_from_row(
                    persisted, session_id=self.session_id, source=source)))
                self._artifact_streams[source] = stamp, cached[1]

    def load_attachment_records(self, *, limit: int = 200) -> list[dict[str, Any]]:
        return load_workspace_attachment_records(self.paths, limit=limit)

    def materialize_attachment_records(
        self,
        *,
        context_payload: Mapping[str, Any] | None = None,
        project_path: str = "",
        retention_mode: str = "metadata_only",
        artifact_ref_limit: int = 200,
    ) -> list[dict[str, Any]]:
        return materialize_workspace_attachment_records(
            self.paths,
            context_payload=context_payload,
            project_path=project_path,
            retention_mode=retention_mode,
            refs=self.load_artifact_refs(limit=artifact_ref_limit),
        )

    def append_context_snapshot(
        self,
        payload: Mapping[str, Any],
        *,
        reason: str = "",
        message_id: str = "",
        action_id: str = "",
        metadata: dict[str, Any] | None = None,
        redaction_policy: RedactionPolicy | None = None,
    ) -> dict[str, Any]:
        self.ensure_session()
        redaction_result = redact_context_payload(
            _jsonable_mapping(payload),
            policy=redaction_policy,
        )
        context_payload = _jsonable_mapping(redaction_result.payload)
        redaction_report = _jsonable_mapping(redaction_result.report)
        snapshot_id = f"ctx_{uuid4().hex}"
        created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        snapshot = {
            "schema_version": 1,
            "id": snapshot_id,
            "session_id": self.session_id,
            "source": str(context_payload.get("source") or ""),
            "competence": str(context_payload.get("competence") or "agent"),
            "subject_type": str(context_payload.get("subject_type") or ""),
            "subject_id": str(context_payload.get("subject_id") or ""),
            "project_path": str(context_payload.get("project_path") or ""),
            "reason": str(reason or ""),
            "message_id": str(message_id or ""),
            "action_id": str(action_id or ""),
            "payload": context_payload,
            "redaction_report": redaction_report,
            "metadata": _jsonable_mapping(metadata),
            "created_at": created_at,
        }
        path = self.paths.context_snapshots_dir / f"{snapshot_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(
            path,
            json.dumps(snapshot, ensure_ascii=False, indent=2, default=str),
            overwrite=True,
        )
        self._refresh_session_index_safe()
        return snapshot

    def load_context_snapshots(self, *, limit: int = 50) -> list[dict[str, Any]]:
        return load_workspace_context_snapshots(self.paths, limit=limit)

    def write_turn_process_files(
        self,
        *,
        turn_id: str | None = None,
        title: str = "",
        summary: str = "",
        status: str = "recorded",
        message_id: str = "",
        action_id: str = "",
        context_snapshot: Mapping[str, Any] | None = None,
        action_plan: Mapping[str, Any] | None = None,
        execution_events: Iterable[Mapping[str, Any]] | None = None,
        artifact_refs: Iterable[Mapping[str, Any]] | None = None,
        before_snapshots: Mapping[str, Any] | None = None,
        after_snapshots: Mapping[str, Any] | None = None,
        redaction_report: Mapping[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.ensure_session()
        payload = write_workspace_turn_process_files(
            self.paths,
            turn_id=turn_id,
            title=title,
            summary=summary,
            status=status,
            message_id=message_id,
            action_id=action_id,
            context_snapshot=context_snapshot,
            action_plan=action_plan,
            execution_events=execution_events,
            artifact_refs=artifact_refs,
            before_snapshots=before_snapshots,
            after_snapshots=after_snapshots,
            redaction_report=redaction_report,
            metadata=metadata,
        )
        self._refresh_session_index_safe()
        return payload

    def load_turn_process_records(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return load_workspace_turn_process_records(self.paths, limit=limit)

    def append_decision_record(
        self,
        *,
        title: str,
        decision: str,
        rationale: str = "",
        status: str = "recorded",
        message_id: str = "",
        action_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.ensure_session()
        record = append_workspace_decision_record(
            self.paths,
            title=title,
            decision=decision,
            rationale=rationale,
            status=status,
            message_id=message_id,
            action_id=action_id,
            metadata=metadata,
        )
        self._refresh_session_index_safe()
        return record

    def publish_turn_documents(self, **turn):
        if self.background_publication is None:
            self.write_turn_process_files(**turn)
        else:
            # Only detached metadata crosses threads. The canonical audit already exists.
            self.background_publication.request(turn=copy.deepcopy(turn))

    def load_decision_records(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return load_workspace_decision_records(self.paths, limit=limit)

    def load_session_summary(self) -> dict[str, Any]:
        return _load_json_object(self.paths.session_summary_json)

    def load_task_memory(self) -> dict[str, Any]:
        """Read explanatory memory; it never restores execution authority."""
        return _load_json_object(self.paths.session_dir / "task_memory.json")

    def write_task_memory(self, payload: Mapping[str, Any]) -> None:
        self.ensure_session()
        path = self.paths.session_dir / "task_memory.json"
        text = json.dumps(dict(payload), ensure_ascii=False, allow_nan=False)
        if self._last_task_memory == text:
            try:
                if path.read_bytes() == text.encode("utf-8"):
                    return
            except FileNotFoundError:
                pass
        write_text_atomic(path, text, overwrite=True)
        self._last_task_memory = text

    def load_session_index(self) -> dict[str, Any]:
        return load_workspace_session_index(self.paths)

    def load_session_metadata(self) -> dict[str, Any]:
        """Authoritative scope, including a save still waiting for indexing."""
        return dict(_load_json_object(self.paths.session_json).get("metadata") or {})

    def refresh_session_index(self) -> dict[str, Any]:
        index = refresh_workspace_session_index(self.paths)
        self._index_refresh_pending = False
        return index

    def publish_session_index(self) -> None:
        """Publish the index now, or once when the enclosing deferral scope ends."""
        self._refresh_session_index_safe()

    @contextmanager
    def defer_session_index_updates(self) -> Iterator[None]:
        """Coalesce automatic projections during one synchronous GUI operation.

        Audit writes are immediate. Explicit refreshes remain synchronous, and
        exceptions still publish an index of the records that were saved.
        """
        self._index_refresh_depth += 1
        try:
            yield
        finally:
            self._index_refresh_depth -= 1
            if self._index_refresh_depth == 0 and self._index_refresh_pending:
                self._refresh_session_index_safe()

    def list_sessions(self, *, limit: int = 100, archived: bool = False) -> list[dict[str, Any]]:
        """Rows for navigation and scoping; full-text search uses ``search_sessions``."""
        return list_workspace_sessions(self.sessions_root, limit=limit, search_text=False, archived=archived)

    def search_sessions(
        self,
        query: str,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        return search_workspace_sessions(
            query,
            sessions_root=self.sessions_root,
            limit=limit,
        )

    def _append_project_mirror_line(self, stream: str, row: Mapping[str, Any]) -> None:
        if not self.mirror_project_history:
            return
        row_payload = _jsonable_mapping(row)
        project_path = _project_path_for_mirror_row(
            row_payload,
            session_payload=_load_json_object(self.paths.session_json),
        )
        if not project_path:
            return
        try:
            mirror_paths = project_workspace_mirror_paths(project_path)
        except ValueError as exc:
            logger.error(
                "agent.workspace.project_mirror_invalid_project_path "
                "session_id=%s stream=%s project_path=%s error=%s",
                self.session_id,
                stream,
                project_path,
                exc,
            )
            return
        try:
            self._write_project_ref(mirror_paths)
            _append_line(
                _project_mirror_stream_path(mirror_paths, stream),
                _mirror_row(
                    row_payload,
                    stream=stream,
                    project_path=str(mirror_paths.project_path),
                    session_dir=str(self.paths.session_dir),
                ),
            )
            refresh_project_mirror_index(mirror_paths)
        except Exception:
            logger.exception(
                "agent.workspace.project_mirror_write_failed "
                "session_id=%s stream=%s project_path=%s mirror_dir=%s",
                self.session_id,
                stream,
                project_path,
                getattr(mirror_paths, "mirror_dir", ""),
            )

    def _refresh_session_index_safe(self) -> None:
        if self._index_refresh_depth:
            self._index_refresh_pending = True
            return
        if self.background_publication is not None:
            self.background_publication.request()
            self._index_refresh_pending = False
            return
        try:
            self.refresh_session_index()
        except Exception:
            logger.exception(
                "agent.workspace.session_index_refresh_failed session_id=%s path=%s",
                self.session_id,
                self.paths.session_index_json,
            )

    def _write_project_ref(self, mirror_paths: AgentProjectMirrorPaths) -> None:
        session_payload = _load_json_object(self.paths.session_json)
        session_ref = {
            "session_id": self.session_id,
            "session_dir": str(self.paths.session_dir),
            "created_at": str(session_payload.get("created_at") or ""),
            "metadata": _jsonable_mapping(session_payload.get("metadata")),
        }
        existing = _load_json_object(mirror_paths.project_ref_json)
        sessions = list(existing.get("sessions") or [])
        sessions = [
            item
            for item in sessions
            if isinstance(item, Mapping)
            and str(item.get("session_id") or "") != self.session_id
        ]
        sessions.append(session_ref)
        payload = {
            "schema_version": 1,
            "project_path": str(mirror_paths.project_path),
            "project_dir": str(mirror_paths.project_dir),
            "mirror_dir": str(mirror_paths.mirror_dir),
            "updated_at": _now_iso(),
            "sessions": sessions,
        }
        mirror_paths.project_ref_json.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(
            mirror_paths.project_ref_json,
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            overwrite=True,
        )


def list_workspace_sessions(
    sessions_root: str | Path | None = None,
    *,
    limit: int = 100,
    search_text: bool = True,
    archived: bool = False,
) -> list[dict[str, Any]]:
    """List indexed sessions, newest first. ``archived`` adds the dialogues of the archive; their rows say
    ``archived: True`` and their files cannot be read until ``session_storage.restore_dialogue``.

    An index holds the full text of its session. ``search_text=False`` returns
    rows without that field and reuses the rows of unchanged index files, so a
    list refresh costs one directory scan and a stat per session instead of
    reading every session's history.
    """
    root = Path(sessions_root) if sessions_root else default_sessions_root()
    session_ids = [entry.name for entry in dialogue_folders(root)]
    rows: list[dict[str, Any]] = []
    listed: set[str] = set()
    for session_id in session_ids:
        try:
            paths = AgentSessionPaths(root=root, session_id=session_id)
            listed.add(str(paths.session_index_json))
            row = load_workspace_session_index(paths) if search_text else _session_list_row(paths)
        except Exception:
            logger.exception(
                "agent.workspace.session_index_load_failed session_id=%s path=%s",
                session_id,
                root / session_id / "session_index.json",
            )
            continue
        if row:
            rows.append(row)
    if not search_text:
        prefix = str(root) + os.sep
        for key in [key for key in _SESSION_LIST_ROWS if key.startswith(prefix) and key not in listed]:
            _SESSION_LIST_ROWS.pop(key, None)
    if archived:
        rows.extend(archived_rows(root, set(session_ids), search_text=search_text))
    rows.sort(
        key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""),
        reverse=True,
    )
    return rows[: max(1, int(limit))]


def _session_list_row(paths: AgentSessionPaths) -> dict[str, Any]:
    key = str(paths.session_index_json)
    identity = _file_identity(paths.session_index_json)
    cached = _SESSION_LIST_ROWS.get(key)
    if identity is not None and cached is not None and cached[0] == identity:
        return copy.deepcopy(cached[1])
    row = {
        name: value
        for name, value in load_workspace_session_index(paths).items()
        if name != "search_text"
    }
    # A missing or invalid index is rebuilt by the load and a writer may publish
    # a newer one meanwhile: keep the row only for the file that was read.
    if row and identity is not None and _file_identity(paths.session_index_json) == identity:
        _SESSION_LIST_ROWS[key] = (identity, copy.deepcopy(row))
    else:
        _SESSION_LIST_ROWS.pop(key, None)
    return row


def _file_identity(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def search_workspace_sessions(
    query: str,
    *,
    sessions_root: str | Path | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Full-text search over live and archived sessions, newest first."""
    needle = str(query or "").strip().lower()
    sessions = list_workspace_sessions(sessions_root, limit=10_000, archived=True)
    if not needle:
        return sessions[: max(1, int(limit))]
    tokens = [part for part in needle.split() if part]
    matches: list[dict[str, Any]] = []
    for row in sessions:
        blob = _session_search_blob(row)
        if all(token in blob for token in tokens):
            item = dict(row)
            item["match_excerpt"] = _match_excerpt(blob, tokens[0])
            matches.append(item)
            if len(matches) >= max(1, int(limit)):
                break
    return matches


def archive_description(paths: AgentSessionPaths) -> dict[str, Any]:
    """What the lists and the search keep of a dialogue that goes to the archive. Writes nothing: the
    folder is being packed."""
    row = _session_index_row(paths, _load_json_object(paths.session_json))
    row.pop("search_text")
    text = "\n".join(str(message.get("content") or "") for message in _chat_rows(paths.messages_jsonl, limit=10_000)
                     if message.get("role") in {"user", "assistant"})
    return dict(row=row, title=session_title(paths, row), search=text[:_ARCHIVED_SEARCH_CHARS])


def session_title(paths: AgentSessionPaths, row: Mapping[str, Any]) -> str:
    """The summary's title, or the beginning of the first request; "" for an empty dialogue."""
    title = str(row.get("session_summary", {}).get("title") or "").strip()
    if title and title not in {paths.session_id, "Agent session " + paths.session_id}:
        return title
    # Only a bounded prefix is needed; never read native provider transcripts.
    try:
        with paths.messages_jsonl.open("rb") as stream:
            prefix = stream.read(64 * 1024)
    except OSError:
        return ""
    title, edits_of = "", None
    for line in prefix.splitlines():
        try:
            message = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(message, dict) or message.get("role") != "user" or title and message.get("id") != edits_of:
            continue
        title, edits_of = " ".join(str(message.get("content") or "").split()), message.get("id") or ""
    return title[:77] + "…" if len(title) > 80 else title


def load_workspace_session_index(paths: AgentSessionPaths) -> dict[str, Any]:
    row = _load_json_object(paths.session_index_json)
    if not row:
        return refresh_workspace_session_index(paths)
    if str(row.get("session_id") or "") != paths.session_id:
        logger.error(
            "agent.workspace.session_index_session_mismatch "
            "session_id=%s path=%s indexed_session_id=%s",
            paths.session_id,
            paths.session_index_json,
            row.get("session_id"),
        )
        return refresh_workspace_session_index(paths)
    if int(row.get("schema_version") or 0) != 1:
        logger.error(
            "agent.workspace.session_index_schema_unsupported "
            "session_id=%s path=%s schema_version=%s",
            paths.session_id,
            paths.session_index_json,
            row.get("schema_version"),
        )
        return refresh_workspace_session_index(paths)
    return row


def refresh_workspace_session_index(paths: AgentSessionPaths) -> dict[str, Any]:
    session_payload = _load_json_object(paths.session_json)
    if not session_payload:
        return {}
    row = _session_index_row(paths, session_payload)
    paths.session_index_json.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        paths.session_index_json,
        json.dumps(row, ensure_ascii=False, indent=2, default=str),
        overwrite=True,
    )
    return row


def project_workspace_mirror_paths(project_path: str | Path) -> AgentProjectMirrorPaths:
    raw_path = Path(project_path).expanduser()
    if not str(raw_path).strip():
        raise ValueError("Agent project mirror requires a project path")
    if not raw_path.is_absolute():
        raise ValueError("Agent project mirror requires an absolute project path")
    project_dir = raw_path if raw_path.is_dir() else raw_path.parent
    if not str(project_dir):
        raise ValueError("Agent project mirror requires a project directory")
    return AgentProjectMirrorPaths(
        project_path=raw_path,
        project_dir=project_dir,
    )


def load_project_mirror_rows(
    project_path: str | Path,
    stream: str,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    mirror_paths = project_workspace_mirror_paths(project_path)
    return _tail_jsonl(
        _project_mirror_stream_path(mirror_paths, stream),
        limit=limit,
    )


def load_project_mirror_index(project_path: str | Path) -> dict[str, Any]:
    mirror_paths = project_workspace_mirror_paths(project_path)
    index = _load_json_object(mirror_paths.mirror_index_json)
    if index:
        return index
    return refresh_project_mirror_index(mirror_paths)


def refresh_project_mirror_index(
    mirror_paths: AgentProjectMirrorPaths,
) -> dict[str, Any]:
    project_ref = _load_json_object(mirror_paths.project_ref_json)
    messages = _tail_jsonl(mirror_paths.messages_mirror_jsonl, limit=10_000)
    timeline = _tail_jsonl(mirror_paths.timeline_mirror_jsonl, limit=10_000)
    actions = _tail_jsonl(mirror_paths.actions_mirror_jsonl, limit=10_000)
    streams = {
        "messages": _project_mirror_stream_summary(messages),
        "timeline": _project_mirror_stream_summary(timeline),
        "actions": _project_mirror_stream_summary(actions),
    }
    session_ids = sorted(
        {
            str(row.get("session_id") or "")
            for rows in (messages, timeline, actions)
            for row in rows
            if str(row.get("session_id") or "").strip()
        }
    )
    payload = {
        "schema_version": 1,
        "project_path": str(mirror_paths.project_path),
        "project_dir": str(mirror_paths.project_dir),
        "mirror_dir": str(mirror_paths.mirror_dir),
        "indexed_at": _now_iso(),
        "project_ref_updated_at": str(project_ref.get("updated_at") or ""),
        "session_count": len(session_ids),
        "sessions": session_ids,
        "streams": streams,
        "search_text": _json_text(
            {
                "project_ref": project_ref,
                "messages": messages,
                "timeline": timeline,
                "actions": actions,
            }
        ),
    }
    mirror_paths.mirror_index_json.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        mirror_paths.mirror_index_json,
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        overwrite=True,
    )
    return payload


def audit_project_mirror(project_path: str | Path) -> dict[str, Any]:
    mirror_paths = project_workspace_mirror_paths(project_path)
    project_ref = _load_json_object(mirror_paths.project_ref_json)
    index = _load_json_object(mirror_paths.mirror_index_json)
    stream_rows = {
        "messages": _tail_jsonl(mirror_paths.messages_mirror_jsonl, limit=10_000),
        "timeline": _tail_jsonl(mirror_paths.timeline_mirror_jsonl, limit=10_000),
        "actions": _tail_jsonl(mirror_paths.actions_mirror_jsonl, limit=10_000),
    }
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    expected_project = str(mirror_paths.project_path)
    if not project_ref:
        errors.append({"code": "project_ref_missing"})
    elif str(project_ref.get("project_path") or "") != expected_project:
        errors.append(
            {
                "code": "project_ref_path_mismatch",
                "expected": expected_project,
                "actual": str(project_ref.get("project_path") or ""),
            }
        )
    ref_session_ids = {
        str(item.get("session_id") or "").strip()
        for item in list(project_ref.get("sessions") or [])
        if isinstance(item, Mapping) and str(item.get("session_id") or "").strip()
    }
    stream_session_ids: set[str] = set()
    stream_counts: dict[str, int] = {}
    for stream, rows in stream_rows.items():
        stream_counts[stream] = len(rows)
        for row in rows:
            session_id = str(row.get("session_id") or "").strip()
            if not session_id:
                errors.append({"code": "mirror_row_session_missing", "stream": stream})
            else:
                stream_session_ids.add(session_id)
            row_project_path = str(row.get("project_path") or "").strip()
            if row_project_path and row_project_path != expected_project:
                errors.append(
                    {
                        "code": "mirror_row_project_mismatch",
                        "stream": stream,
                        "session_id": session_id,
                        "actual": row_project_path,
                    }
                )
    for session_id in sorted(stream_session_ids - ref_session_ids):
        errors.append({"code": "mirror_session_ref_missing", "session_id": session_id})
    for session_id in sorted(ref_session_ids - stream_session_ids):
        warnings.append({"code": "mirror_session_has_no_rows", "session_id": session_id})
    if not index:
        errors.append({"code": "mirror_index_missing"})
    else:
        indexed_streams = _mapping(index.get("streams"))
        for stream, actual_count in stream_counts.items():
            indexed_count = int(_mapping(indexed_streams.get(stream)).get("count") or 0)
            if indexed_count != actual_count:
                errors.append(
                    {
                        "code": "mirror_index_count_mismatch",
                        "stream": stream,
                        "indexed": indexed_count,
                        "actual": actual_count,
                    }
                )
        indexed_sessions = {
            str(item or "").strip()
            for item in list(index.get("sessions") or [])
            if str(item or "").strip()
        }
        if indexed_sessions != stream_session_ids:
            errors.append(
                {
                    "code": "mirror_index_sessions_mismatch",
                    "indexed": sorted(indexed_sessions),
                    "actual": sorted(stream_session_ids),
                }
            )
    return {
        "status": "error" if errors else "warning" if warnings else "ok",
        "project_path": expected_project,
        "mirror_dir": str(mirror_paths.mirror_dir),
        "reference_session_ids": sorted(ref_session_ids),
        "stream_session_ids": sorted(stream_session_ids),
        "stream_counts": stream_counts,
        "errors": errors,
        "warnings": warnings,
    }


def collect_workspace_artifact_refs(
    paths: AgentSessionPaths,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Collect metadata-only artifact refs from a workspace session.

    The store deliberately does not open or validate referenced files. Producer
    modules keep ownership of heavy artifacts and expose only compact refs.
    """

    return _collect_artifact_refs(paths, limit, {})


def _stream_stamp(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _collect_artifact_refs(paths, limit, streams):
    unique = {}
    for source, path in (("message", paths.messages_jsonl), ("action", paths.actions_jsonl),
                         ("timeline", paths.timeline_jsonl)):
        stamp = _stream_stamp(path)
        if stamp is None:
            streams.pop(source, None)
            continue
        cached = streams.get(source)
        if cached is None or cached[0] != stamp:
            by_row = deque((tuple(_artifact_refs_from_row(row, session_id=paths.session_id, source=source))
                            for row in _tail_jsonl(path, limit=10_000)), maxlen=10_000)
            cached = streams[source] = (stamp, by_row)
        for row in cached[1]:
            for ref in row:
                key = tuple(str(ref.get(field) or "") for field in ("id", "uri", "path", "source_id"))
                unique.setdefault(key, ref)
    return copy.deepcopy(list(unique.values())[-max(1, int(limit)):])


def load_workspace_context_snapshots(
    paths: AgentSessionPaths,
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    snapshots_dir = paths.context_snapshots_dir
    if not snapshots_dir.exists():
        return []
    if not snapshots_dir.is_dir():
        logger.error(
            "agent.workspace.context_snapshots_not_dir path=%s",
            snapshots_dir,
        )
        return []
    # A snapshot file is written once, so the newest files hold the newest
    # snapshots: read those, not every snapshot of a long session.
    with os.scandir(snapshots_dir) as entries:
        files = sorted(
            (
                (entry.stat().st_mtime_ns, entry.name)
                for entry in entries
                if entry.name.endswith(".json") and entry.is_file()
            ),
            reverse=True,
        )
    wanted = max(1, int(limit))
    snapshots: list[dict[str, Any]] = []
    boundary = None
    for written_at, name in files:
        if len(snapshots) >= wanted and written_at != boundary:
            break
        boundary = written_at
        path = snapshots_dir / name
        payload = _load_json_object(path)
        if not payload:
            continue
        if str(payload.get("session_id") or paths.session_id) != paths.session_id:
            logger.error(
                "agent.workspace.context_snapshot_wrong_session "
                "path=%s session_id=%s expected=%s",
                path,
                payload.get("session_id"),
                paths.session_id,
            )
            continue
        snapshots.append(payload)
    snapshots.sort(
        key=lambda row: (
            str(row.get("created_at") or ""),
            str(row.get("id") or ""),
        ),
    )
    return snapshots[-max(1, int(limit)) :]


def write_workspace_turn_process_files(
    paths: AgentSessionPaths,
    *,
    turn_id: str | None = None,
    title: str = "",
    summary: str = "",
    status: str = "recorded",
    message_id: str = "",
    action_id: str = "",
    context_snapshot: Mapping[str, Any] | None = None,
    action_plan: Mapping[str, Any] | None = None,
    execution_events: Iterable[Mapping[str, Any]] | None = None,
    artifact_refs: Iterable[Mapping[str, Any]] | None = None,
    before_snapshots: Mapping[str, Any] | None = None,
    after_snapshots: Mapping[str, Any] | None = None,
    redaction_report: Mapping[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_turn_id = _normalize_turn_id(turn_id)
    created_at = _now_iso()
    turn_dir = paths.turn_dir(normalized_turn_id)
    turn_dir.mkdir(parents=True, exist_ok=True)

    file_refs: list[dict[str, str]] = []
    context_snapshot_payload = _jsonable_mapping(context_snapshot)
    if context_snapshot_payload:
        file_refs.append(
            _write_turn_json_file(
                turn_dir / "context_snapshot.json",
                context_snapshot_payload,
                label="context_snapshot",
            )
        )
    action_plan_payload = _jsonable_mapping(action_plan)
    if action_plan_payload:
        file_refs.append(
            _write_turn_json_file(
                turn_dir / "action_plan.json",
                action_plan_payload,
                label="action_plan",
            )
        )
    artifact_ref_rows = _jsonable_mapping_list(artifact_refs)
    if artifact_ref_rows:
        file_refs.append(
            _write_turn_json_file(
                turn_dir / "artifact_refs.json",
                {"schema_version": 1, "artifact_refs": artifact_ref_rows},
                label="artifact_refs",
            )
        )
    redaction_payload = _jsonable_mapping(redaction_report)
    if redaction_payload:
        file_refs.append(
            _write_turn_json_file(
                turn_dir / "redaction_report.json",
                redaction_payload,
                label="redaction_report",
            )
        )
    file_refs.extend(
        _write_turn_snapshot_group(turn_dir / "before", before_snapshots, label="before")
    )
    file_refs.extend(
        _write_turn_snapshot_group(turn_dir / "after", after_snapshots, label="after")
    )

    execution_rows = _normalize_execution_events(
        execution_events,
        turn_id=normalized_turn_id,
        created_at=created_at,
    )
    execution_log_path = turn_dir / "execution_log.jsonl"
    execution_log_path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        execution_log_path,
        "".join(
            json.dumps(row, ensure_ascii=False, default=str) + "\n"
            for row in execution_rows
        ),
        overwrite=True,
    )
    file_refs.append({"kind": "execution_log", "path": str(execution_log_path)})

    turn_payload = {
        "schema_version": 1,
        "turn_id": normalized_turn_id,
        "session_id": paths.session_id,
        "title": str(title or ""),
        "summary": str(summary or ""),
        "status": str(status or "recorded"),
        "message_id": str(message_id or ""),
        "action_id": str(action_id or ""),
        "metadata": _jsonable_mapping(metadata),
        "created_at": created_at,
        "updated_at": created_at,
        "files": file_refs,
    }
    turn_md = turn_dir / "turn.md"
    write_text_atomic(
        turn_md,
        _render_turn_markdown(turn_payload),
        overwrite=True,
    )
    turn_payload["files"].append({"kind": "turn_markdown", "path": str(turn_md)})
    _write_turn_json_file(turn_dir / "turn.json", turn_payload, label="turn")
    return turn_payload


def load_workspace_turn_process_records(
    paths: AgentSessionPaths,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    turns_dir = paths.turns_dir
    if not turns_dir.exists():
        return []
    if not turns_dir.is_dir():
        logger.error("agent.workspace.turns_not_dir path=%s", turns_dir)
        return []
    rows: list[dict[str, Any]] = []
    for path in turns_dir.glob("*/turn.json"):
        payload = _load_json_object(path)
        if not payload:
            continue
        if str(payload.get("session_id") or paths.session_id) != paths.session_id:
            logger.error(
                "agent.workspace.turn_wrong_session path=%s session_id=%s expected=%s",
                path,
                payload.get("session_id"),
                paths.session_id,
            )
            continue
        rows.append(payload)
    rows.sort(
        key=lambda row: (
            str(row.get("updated_at") or row.get("created_at") or ""),
            str(row.get("turn_id") or ""),
        ),
    )
    return rows[-max(1, int(limit)) :]


def append_workspace_decision_record(
    paths: AgentSessionPaths,
    *,
    title: str,
    decision: str,
    rationale: str = "",
    status: str = "recorded",
    message_id: str = "",
    action_id: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    title_text = str(title or "").strip()
    decision_text = str(decision or "").strip()
    if not title_text:
        raise ValueError("Agent decision title must not be empty")
    if not decision_text:
        raise ValueError("Agent decision text must not be empty")
    record = {
        "schema_version": 1,
        "id": f"dec_{uuid4().hex}",
        "session_id": paths.session_id,
        "title": title_text,
        "decision": decision_text,
        "rationale": str(rationale or ""),
        "status": str(status or "recorded"),
        "message_id": str(message_id or ""),
        "action_id": str(action_id or ""),
        "metadata": _jsonable_mapping(metadata),
        "created_at": _now_iso(),
    }
    _append_line(paths.decisions_jsonl, record)
    paths.decisions_md.parent.mkdir(parents=True, exist_ok=True)
    with open(paths.decisions_md, "a", encoding="utf-8") as fh:
        fh.write(_render_decision_markdown(record))
    return record


def load_workspace_decision_records(
    paths: AgentSessionPaths,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    return _tail_jsonl(paths.decisions_jsonl, limit=limit)


def load_workspace_attachment_records(
    paths: AgentSessionPaths,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    rows = _tail_jsonl(paths.attachments_index_jsonl, limit=10_000)
    if not rows:
        return []
    latest_by_key: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in rows:
        key = _attachment_record_key(row)
        latest_by_key[key] = row
    items = [_with_compressed_image(row) for row in latest_by_key.values()]
    items.sort(
        key=lambda row: (
            str(row.get("created_at") or ""),
            str(row.get("id") or ""),
        )
    )
    return items[-max(1, int(limit)) :]


def _with_compressed_image(row: dict[str, Any]) -> dict[str, Any]:
    """Ageing replaces an image by its JPEG and leaves the journal as it was."""
    stored = Path(str(row.get("stored_path") or ""))
    if stored.suffix.lower() in {".png", ".bmp"} and not stored.is_file():
        smaller = stored.with_suffix(".jpg")
        if smaller.is_file():
            return {**row, "stored_path": str(smaller), "mime_type": "image/jpeg",
                    "byte_size": smaller.stat().st_size}
    return row


def materialize_workspace_attachment_records(
    paths: AgentSessionPaths,
    *,
    context_payload: Mapping[str, Any] | None = None,
    project_path: str = "",
    retention_mode: str = "metadata_only",
    refs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized_mode = _normalize_attachment_retention_mode(retention_mode)
    if context_payload:
        refs.extend(
            _collect_context_attachment_refs(
                context_payload,
                session_id=paths.session_id,
            )
        )
    refs = _dedupe_attachment_refs(refs)
    existing = {
        _attachment_record_key(row): row
        for row in load_workspace_attachment_records(paths, limit=10_000)
    }
    project_hint = str(project_path or context_payload and context_payload.get("project_path") or "").strip()
    for ref in refs:
        key = _attachment_record_key(ref)
        previous = existing.get(key)
        if previous and _attachment_record_satisfies_policy(
            previous,
            paths,
            retention_mode=normalized_mode,
        ):
            continue
        record = _materialize_attachment_record(
            paths,
            ref=ref,
            retention_mode=normalized_mode,
            project_path=project_hint,
        )
        _append_line(paths.attachments_index_jsonl, record)
        existing[key] = record
    items = list(existing.values())
    items.sort(
        key=lambda row: (
            str(row.get("created_at") or ""),
            str(row.get("id") or ""),
        )
    )
    # Only historical refs are paged. Every ref already selected in the current
    # context must survive materialization, including existing records.
    selected_keys = {_attachment_record_key(ref) for ref in refs}
    return [item for item in items if _attachment_record_key(item) in selected_keys]


def _append_line(path: Path, event: dict[str, Any]) -> tuple[dict, int]:
    safe_event = _jsonable_mapping(event)
    line = json.dumps(safe_event, ensure_ascii=False, default=str) + "\n"
    encoded = line.encode("utf-8")
    if len(encoded) > _MAX_JSONL_RECORD_BYTES:
        raise ValueError("Agent workspace record exceeds the 8 MiB limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as fh:
        fh.write(encoded)
    return safe_event, len(encoded)


def _collect_context_attachment_refs(
    context_payload: Mapping[str, Any],
    *,
    session_id: str,
) -> list[dict[str, Any]]:
    from .artifact_consent import collect_context_artifact_refs

    refs = collect_context_artifact_refs(
        context_payload,
    )
    rows: list[dict[str, Any]] = []
    for index, ref in enumerate(refs):
        if not isinstance(ref, Mapping):
            logger.error(
                "agent.workspace.context_attachment_ref_invalid "
                "session_id=%s index=%s type=%s",
                session_id,
                index,
                type(ref).__name__,
            )
            continue
        rows.append(
            _normalize_artifact_ref(
                ref,
                session_id=session_id,
                source="context",
                source_id=str(context_payload.get("subject_id") or "context"),
                source_path="context_payload",
                index=index,
                action_kind="",
                message_id="",
                created_at=_now_iso(),
            )
        )
    return [row for row in rows if row]


def _dedupe_attachment_refs(refs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for ref in refs:
        data = _mapping(ref)
        if not data:
            continue
        key = _attachment_record_key(data)
        if key in seen:
            continue
        seen.add(key)
        rows.append(data)
    return rows


def _attachment_record_satisfies_policy(
    row: Mapping[str, Any],
    paths: AgentSessionPaths,
    *,
    retention_mode: str,
) -> bool:
    current_mode = _normalize_attachment_retention_mode(
        row.get("retention_mode")
    )
    desired_mode = _normalize_attachment_retention_mode(retention_mode)
    if desired_mode == "metadata_only":
        return True
    if desired_mode == "thumbnails":
        if current_mode == "full_project_artifacts":
            stored_path = _path_from_session_value(paths, row.get("stored_path"))
            return stored_path.is_file()
        thumbnail_path = _path_from_session_value(
            paths,
            row.get("thumbnail_path"),
        )
        return thumbnail_path.is_file()
    if current_mode != "full_project_artifacts":
        return False
    stored_path = _path_from_session_value(paths, row.get("stored_path"))
    if not stored_path.is_file():
        return False
    media_kind = str(row.get("media_kind") or "")
    if media_kind == "image":
        thumbnail_path = _path_from_session_value(
            paths,
            row.get("thumbnail_path"),
        )
        return thumbnail_path.is_file()
    return True


def _materialize_attachment_record(
    paths: AgentSessionPaths,
    *,
    ref: Mapping[str, Any],
    retention_mode: str,
    project_path: str,
) -> dict[str, Any]:
    data = _mapping(ref)
    artifact_id = str(data.get("id") or data.get("artifact_id") or uuid4().hex)
    source_path = _resolve_attachment_source_path(
        data,
        project_path=project_path,
    )
    source_file = Path(source_path) if source_path else None
    label = str(data.get("label") or artifact_id)
    mime_type = _guess_mime_type(source_file, data)
    media_kind = "image" if mime_type.startswith("image/") else "artifact"
    metadata = _jsonable_mapping(data.get("metadata"))
    status = "indexed"
    stored_path = ""
    thumbnail_path = ""
    error_code = ""
    byte_size = 0
    width = 0
    height = 0

    if source_file and source_file.exists():
        try:
            byte_size = int(source_file.stat().st_size)
        except OSError:
            logger.exception(
                "agent.workspace.attachment_stat_failed source_path=%s",
                source_file,
            )
        if retention_mode == "full_project_artifacts":
            try:
                stored_path = _copy_attachment_file(
                    paths,
                    source_file,
                    artifact_id=artifact_id,
                )
                status = "stored"
            except Exception:
                logger.exception(
                    "agent.workspace.attachment_copy_failed source_path=%s",
                    source_file,
                )
                status = "error"
                error_code = "agent.attachment.copy_failed"
        elif retention_mode == "thumbnails" and media_kind != "image":
            status = "indexed_non_image"
        if media_kind == "image" and retention_mode in {
            "thumbnails",
            "full_project_artifacts",
        }:
            try:
                thumbnail_path, width, height = _write_attachment_thumbnail(
                    paths,
                    source_file,
                    artifact_id=artifact_id,
                )
                if status == "indexed":
                    status = "thumbnail_ready"
            except Exception:
                logger.exception(
                    "agent.workspace.attachment_thumbnail_failed source_path=%s",
                    source_file,
                )
                if not error_code:
                    error_code = "agent.attachment.thumbnail_failed"
                status = "error" if status == "indexed" else status
    else:
        status = "reference_only"
        if str(data.get("path") or "").strip():
            error_code = "agent.attachment.source_missing"
            logger.error(
                "agent.workspace.attachment_source_missing "
                "artifact_id=%s path=%s project_path=%s",
                artifact_id,
                data.get("path"),
                project_path,
            )
        elif str(data.get("uri") or "").strip():
            error_code = "agent.attachment.uri_only"
        else:
            error_code = "agent.attachment.unresolved_ref"
            logger.error(
                "agent.workspace.attachment_unresolved_ref artifact_id=%s",
                artifact_id,
            )

    payload = AgentStoredAttachment(
        id=f"att_{uuid4().hex}",
        session_id=paths.session_id,
        artifact_id=artifact_id,
        label=label,
        media_kind=media_kind,
        status=status,
        retention_mode=retention_mode,
        source_path=str(source_file) if source_file else "",
        stored_path=stored_path,
        thumbnail_path=thumbnail_path,
        uri=str(data.get("uri") or ""),
        mime_type=mime_type,
        byte_size=byte_size,
        width=width,
        height=height,
        message_id=str(data.get("message_id") or ""),
        action_kind=str(data.get("action_kind") or ""),
        error_code=error_code,
        metadata={
            "source": str(data.get("source") or ""),
            "source_id": str(data.get("source_id") or ""),
            "ref_path": str(data.get("path") or ""),
            "project_path": project_path,
            **metadata,
        },
        created_at=_now_iso(),
    ).as_dict()
    return payload


def _normalize_attachment_retention_mode(value: Any) -> str:
    normalized = str(value or "").strip() or "metadata_only"
    if normalized not in {
        "metadata_only",
        "thumbnails",
        "full_project_artifacts",
    }:
        logger.error(
            "agent.workspace.invalid_attachment_retention_mode value=%s",
            value,
        )
        return "metadata_only"
    return normalized


def _resolve_attachment_source_path(
    ref: Mapping[str, Any],
    *,
    project_path: str,
) -> str:
    raw_path = str(ref.get("path") or "").strip()
    if not raw_path:
        return ""
    source_path = Path(raw_path).expanduser()
    if source_path.is_absolute():
        return str(source_path)
    project_dir = _project_dir_from_project_path(project_path)
    if project_dir is None:
        logger.error(
            "agent.workspace.attachment_relative_path_without_project "
            "artifact_id=%s path=%s",
            ref.get("id"),
            raw_path,
        )
        return ""
    return str((project_dir / raw_path).resolve())


def _project_dir_from_project_path(project_path: str) -> Path | None:
    text = str(project_path or "").strip()
    if not text:
        return None
    path = Path(text).expanduser()
    if not path.is_absolute():
        logger.error(
            "agent.workspace.attachment_project_path_not_absolute path=%s",
            project_path,
        )
        return None
    return path if path.is_dir() else path.parent


def _guess_mime_type(source_file: Path | None, ref: Mapping[str, Any]) -> str:
    explicit = str(_mapping(ref.get("metadata")).get("mime_type") or "").strip()
    if explicit:
        return explicit
    candidates = [
        str(source_file) if source_file is not None else "",
        str(ref.get("path") or ""),
        str(ref.get("uri") or ""),
    ]
    for candidate in candidates:
        mime_type, _ = mimetypes.guess_type(candidate)
        if mime_type:
            return mime_type
    return "application/octet-stream"


def _copy_attachment_file(
    paths: AgentSessionPaths,
    source_file: Path,
    *,
    artifact_id: str,
) -> str:
    safe_name = _sanitize_attachment_name(source_file.stem)
    token = _attachment_file_token(artifact_id, source_file)
    suffix = "." + _sanitize_attachment_name(source_file.suffix[1:])[:20] if source_file.suffix else ""
    target = paths.attachment_files_dir / f"{token}_{safe_name}{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".attachment_", dir=target.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output, source_file.open("rb") as source:
            shutil.copyfileobj(source, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        publish_staged_file(temporary, target, overwrite=True)
    finally:
        temporary.unlink(missing_ok=True)
    return str(target)


def _write_attachment_thumbnail(
    paths: AgentSessionPaths,
    source_file: Path,
    *,
    artifact_id: str,
) -> tuple[str, int, int]:
    image = QImage(str(source_file))
    if image.isNull():
        raise ValueError(f"Failed to load image for thumbnail: {source_file}")
    width = int(image.width())
    height = int(image.height())
    scaled = image.scaled(
        256,
        256,
        aspectMode=Qt.AspectRatioMode.KeepAspectRatio,
        mode=Qt.TransformationMode.SmoothTransformation,
    )
    target = paths.attachment_thumbnails_dir / f"{_attachment_file_token(artifact_id, source_file)}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    from PySide6.QtCore import QIODevice, QSaveFile

    output = QSaveFile(str(target))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    try:
        if not scaled.save(output, "PNG") or not output.commit():
            raise OSError(f"Failed to save thumbnail: {target}")
    finally:
        output.cancelWriting()
    return str(target), width, height


def _sanitize_attachment_name(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip())
    return text.strip("._")[:80] or "attachment"


def _attachment_file_token(artifact_id: str, source_file: Path) -> str:
    identity = json.dumps([artifact_id, str(source_file.resolve())], ensure_ascii=False)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _validate_workspace_component(value: str, *, label: str) -> None:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", value)
        or value in {".", ".."}
        or value.endswith(".")
        or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", value, re.IGNORECASE)
    ):
        raise ValueError(f"Agent {label} must be a safe portable path component")


def _normalize_turn_id(value: str | None) -> str:
    if value is None:
        return f"turn_{uuid4().hex}"
    _validate_workspace_component(value, label="turn_id")
    return value


def _write_turn_json_file(path: Path, payload: Any, *, label: str) -> dict[str, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        overwrite=True,
    )
    return {"kind": label, "path": str(path)}


def _write_turn_snapshot_group(
    root: Path,
    snapshots: Mapping[str, Any] | None,
    *,
    label: str,
) -> list[dict[str, str]]:
    if snapshots is None:
        return []
    if not isinstance(snapshots, Mapping):
        raise ValueError(f"Agent turn {label}_snapshots must be a mapping")
    refs: list[dict[str, str]] = []
    names: set[str] = set()
    prepared: list[tuple[str, Any]] = []
    for name, payload in snapshots.items():
        safe_name = _sanitize_attachment_name(str(name or "snapshot"))
        if safe_name.casefold() in names:
            raise ValueError(f"Agent turn snapshot names collide: {name!r}")
        _validate_workspace_component(safe_name, label="snapshot name")
        names.add(safe_name.casefold())
        prepared.append((safe_name, payload))
    for safe_name, payload in prepared:
        refs.append(
            _write_turn_json_file(
                root / f"{safe_name}.json",
                payload,
                label=f"{label}_snapshot",
            )
        )
    return refs


def _jsonable_mapping_list(
    rows: Iterable[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    if rows is None:
        return []
    result: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"Agent turn artifact_refs[{index}] must be a mapping")
        result.append(_jsonable_mapping(row))
    return result


def _normalize_execution_events(
    rows: Iterable[Mapping[str, Any]] | None,
    *,
    turn_id: str,
    created_at: str,
) -> list[dict[str, Any]]:
    if rows is None:
        return [
            {
                "schema_version": 1,
                "turn_id": turn_id,
                "event": "turn_recorded",
                "status": "recorded",
                "created_at": created_at,
            }
        ]
    result: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(
                f"Agent turn execution_events[{index}] must be a mapping"
            )
        payload = _jsonable_mapping(row)
        payload.setdefault("schema_version", 1)
        payload.setdefault("turn_id", turn_id)
        payload.setdefault("created_at", created_at)
        payload.setdefault("event", f"event_{index}")
        result.append(payload)
    return result


def _render_turn_markdown(payload: Mapping[str, Any]) -> str:
    title = str(payload.get("title") or payload.get("turn_id") or "Agent turn")
    summary = str(payload.get("summary") or "").strip()
    lines = [
        f"# {title}",
        "",
        summary or "No summary recorded.",
        "",
        f"- Turn: `{payload.get('turn_id')}`",
        f"- Session: `{payload.get('session_id')}`",
        f"- Status: `{payload.get('status')}`",
        f"- Message: `{payload.get('message_id') or 'none'}`",
        f"- Action: `{payload.get('action_id') or 'none'}`",
    ]
    return "\n".join(lines).strip() + "\n"


def _render_decision_markdown(payload: Mapping[str, Any]) -> str:
    lines = [
        f"## {payload.get('title')}",
        "",
        str(payload.get("decision") or ""),
        "",
        f"- Status: `{payload.get('status')}`",
        f"- Message: `{payload.get('message_id') or 'none'}`",
        f"- Action: `{payload.get('action_id') or 'none'}`",
        f"- Created: `{payload.get('created_at')}`",
    ]
    rationale = str(payload.get("rationale") or "").strip()
    if rationale:
        lines.extend(["", f"Rationale: {rationale}"])
    return "\n".join(lines).strip() + "\n\n"


def _attachment_record_key(row: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
            str(row.get("artifact_id") or row.get("id") or ""),
            str(_mapping(row.get("metadata")).get("ref_path") or row.get("path") or ""),
            str(row.get("uri") or ""),
            str(_mapping(row.get("metadata")).get("source_id") or row.get("source_id") or ""),
    )


def _path_from_session_value(
    paths: AgentSessionPaths,
    value: Any,
) -> Path:
    text = str(value or "").strip()
    if not text:
        return paths.attachments_dir / "__missing__"
    return Path(text).expanduser()


def _project_mirror_stream_path(
    mirror_paths: AgentProjectMirrorPaths,
    stream: str,
) -> Path:
    normalized = str(stream or "").strip()
    if normalized == "messages":
        return mirror_paths.messages_mirror_jsonl
    if normalized == "timeline":
        return mirror_paths.timeline_mirror_jsonl
    if normalized == "actions":
        return mirror_paths.actions_mirror_jsonl
    raise ValueError(f"Unknown agent project mirror stream: {stream!r}")


def _project_mirror_stream_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    last_row = _last_row(rows)
    return {
        "count": len(rows),
        "last_id": str(last_row.get("id") or ""),
        "last_session_id": str(last_row.get("session_id") or ""),
        "last_created_at": str(last_row.get("created_at") or ""),
    }


def _mirror_row(
    row: Mapping[str, Any],
    *,
    stream: str,
    project_path: str,
    session_dir: str,
) -> dict[str, Any]:
    payload = _jsonable_mapping(row)
    if stream == "messages":
        payload["metadata"] = _without_attached(payload["metadata"])
    payload.setdefault("project_path", project_path)
    payload["mirror"] = {
        "schema_version": 1,
        "stream": stream,
        "project_path": project_path,
        "session_dir": session_dir,
        "mirrored_at": _now_iso(),
    }
    return payload


def _without_attached(metadata: dict[str, Any]) -> dict[str, Any]:
    """The copy in the project has the words of a message, not its objects and pictures (ADR-051, section 9)."""
    kept = {name: value for name, value in metadata.items() if name not in ("objects", "images")}
    if "task_memory" in kept:  # an answer repeats there what the task was given, the objects included
        kept["task_memory"] = {name: value for name, value in kept["task_memory"].items()
                               if name != "goal_and_constraints"}
    return kept


def _project_path_for_mirror_row(
    row: Mapping[str, Any],
    *,
    session_payload: Mapping[str, Any],
) -> str:
    candidates = [
        row.get("project_path"),
        _mapping(row.get("metadata")).get("project_path"),
        _mapping(row.get("context")).get("project_path"),
        _mapping(_mapping(row.get("metadata")).get("context")).get("project_path"),
        _mapping(session_payload.get("metadata")).get("project_path"),
    ]
    for value in candidates:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _tail_jsonl(path: Path, *, limit: int) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return list(deque(_iter_jsonl(path), maxlen=max(1, int(limit))))


def _chat_rows(path: Path, *, limit: int) -> list[dict[str, Any]]:
    """Messages as people see them: an edit replaces its message, delivery records are left out."""
    if not path.exists():
        return []
    rows: dict[Any, dict[str, Any]] = {}
    for number, row in enumerate(_iter_jsonl(path)):
        log = row.get("log")
        if log is not None and "role" not in row:
            continue
        key = row.get("id") or number
        if key not in rows and log is not None and log.get("event") == "edited":
            continue  # its message is older than the requested rows
        rows[key] = row
        if len(rows) > max(1, int(limit)):
            del rows[next(iter(rows))]
    return list(rows.values())


def _iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    with path.open("rb") as stream:
        line_no = 0
        while raw := stream.readline(_MAX_JSONL_RECORD_BYTES + 1):
            line_no += 1
            if len(raw) > _MAX_JSONL_RECORD_BYTES:
                while raw and not raw.endswith(b"\n"):
                    raw = stream.readline(_MAX_JSONL_RECORD_BYTES + 1)
                logger.error("agent.workspace.oversized_jsonl path=%s line=%s", path, line_no)
                continue
            try:
                text = raw.decode("utf-8").strip()
                if not text:
                    continue
                payload = json.loads(text)
            except (UnicodeError, json.JSONDecodeError, RecursionError):
                logger.error("agent.workspace.invalid_jsonl path=%s line=%s", path, line_no)
                continue
            if isinstance(payload, dict):
                yield payload


def _load_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        logger.error("agent.workspace.invalid_json path=%s", path)
        return {}
    if isinstance(payload, dict):
        return payload
    logger.error("agent.workspace.invalid_json_object path=%s", path)
    return {}


def _artifact_refs_from_row(
    row: Mapping[str, Any],
    *,
    session_id: str,
    source: str,
) -> Iterable[dict[str, Any]]:
    source_id = str(row.get("id") or "")
    action_kind = str(row.get("action_kind") or "")
    message_id = str(row.get("message_id") or "")
    if source == "message":
        message_id = source_id
    created_at = str(row.get("created_at") or "")
    for source_path, raw_refs in _artifact_ref_candidate_lists(row):
        if raw_refs is None:
            continue
        if isinstance(raw_refs, Mapping):
            logger.error(
                "agent.workspace.artifact_refs_not_list "
                "source=%s source_id=%s path=%s",
                source,
                source_id,
                source_path,
            )
            raw_refs = [raw_refs]
        if not isinstance(raw_refs, (list, tuple)):
            logger.error(
                "agent.workspace.invalid_artifact_refs "
                "source=%s source_id=%s path=%s type=%s",
                source,
                source_id,
                source_path,
                type(raw_refs).__name__,
            )
            continue
        for index, raw_ref in enumerate(raw_refs):
            ref = _normalize_artifact_ref(
                raw_ref,
                session_id=session_id,
                source=source,
                source_id=source_id,
                source_path=source_path,
                index=index,
                action_kind=action_kind,
                message_id=message_id,
                created_at=created_at,
            )
            if ref:
                yield ref


def _artifact_ref_candidate_lists(
    row: Mapping[str, Any],
) -> Iterable[tuple[str, Any]]:
    yield "artifact_refs", row.get("artifact_refs")
    metadata = _mapping(row.get("metadata"))
    yield "metadata.artifact_refs", metadata.get("artifact_refs")
    for key in ("preview_payload", "output_payload", "diagnostics"):
        payload = _mapping(metadata.get(key))
        yield f"metadata.{key}.artifact_refs", payload.get("artifact_refs")
    proposed_action = _mapping(metadata.get("proposed_action"))
    proposed_preview = _mapping(proposed_action.get("preview_payload"))
    yield (
        "metadata.proposed_action.preview_payload.artifact_refs",
        proposed_preview.get("artifact_refs"),
    )


def _normalize_artifact_ref(
    raw_ref: Any,
    *,
    session_id: str,
    source: str,
    source_id: str,
    source_path: str,
    index: int,
    action_kind: str,
    message_id: str,
    created_at: str,
) -> dict[str, Any]:
    if not isinstance(raw_ref, Mapping):
        logger.error(
            "agent.workspace.invalid_artifact_ref "
            "source=%s source_id=%s path=%s index=%s type=%s",
            source,
            source_id,
            source_path,
            index,
            type(raw_ref).__name__,
        )
        return {}
    data = _jsonable_mapping(raw_ref)
    has_meaningful_ref = any(
        str(data.get(key) or "").strip()
        for key in (
            "id",
            "artifact_id",
            "label",
            "title",
            "name",
            "uri",
            "url",
            "path",
            "relative_path",
        )
    )
    if not has_meaningful_ref:
        logger.error(
            "agent.workspace.empty_artifact_ref "
            "source=%s source_id=%s path=%s index=%s",
            source,
            source_id,
            source_path,
            index,
        )
        return {}
    artifact_id = str(
        data.get("id")
        or data.get("artifact_id")
        or f"{source_id}:{source_path}:{index}"
    )
    uri = str(data.get("uri") or data.get("url") or "")
    path = str(data.get("path") or data.get("relative_path") or "")
    label = str(
        data.get("label")
        or data.get("title")
        or data.get("name")
        or path
        or uri
        or artifact_id
    )
    metadata = _artifact_ref_metadata(data, source_path=source_path)
    return AgentArtifactRef(
        id=artifact_id,
        session_id=session_id,
        kind=str(data.get("kind") or data.get("type") or "artifact"),
        label=label,
        uri=uri,
        path=path,
        source=source,
        source_id=source_id,
        action_kind=action_kind,
        message_id=message_id,
        metadata=metadata,
        created_at=str(data.get("created_at") or created_at),
    ).as_dict()


def _artifact_ref_metadata(
    data: Mapping[str, Any],
    *,
    source_path: str,
) -> dict[str, Any]:
    metadata = _jsonable_mapping(data.get("metadata"))
    metadata["source_path"] = source_path
    canonical_keys = {
        "id",
        "artifact_id",
        "kind",
        "type",
        "label",
        "title",
        "name",
        "uri",
        "url",
        "path",
        "relative_path",
        "created_at",
        "metadata",
    }
    for key, value in data.items():
        if key not in canonical_keys and key not in metadata:
            metadata[str(key)] = value
    return _jsonable_mapping(metadata)


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def resolve_workspace_action_records(
    records: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Annotate source records that already have a persisted decision/result."""
    rows = [_jsonable_mapping(record) for record in records]
    by_id = {str(row.get("id") or ""): row for row in rows if row.get("id")}
    for row in rows:
        metadata = _mapping(row.get("metadata"))
        source_id = str(metadata.get("source_action_record_id") or "").strip()
        if not source_id or source_id not in by_id:
            continue
        source = by_id[source_id]
        source_metadata = _mapping(source.get("metadata"))
        source_metadata["resolved_by_action_record_id"] = str(row.get("id") or "")
        source_metadata["resolution_phase"] = str(metadata.get("phase") or "")
        source_metadata["resolution_status"] = str(row.get("status") or "")
        source["metadata"] = source_metadata
    return rows


def recoverable_workspace_action_records(
    records: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    recoverable: list[dict[str, Any]] = []
    for row in resolve_workspace_action_records(records):
        if str(row.get("status") or "").strip().lower() != "blocked":
            continue
        if str(row.get("error_code") or "") != "agent.confirmation_required":
            continue
        metadata = _mapping(row.get("metadata"))
        if metadata.get("resolved_by_action_record_id"):
            continue
        request = _mapping(metadata.get("action_request"))
        if not str(request.get("kind") or "").strip():
            logger.error(
                "agent.workspace.recovery_request_invalid action_record_id=%s",
                row.get("id"),
            )
            continue
        input_payload = request.get("input_payload", {})
        if not isinstance(input_payload, Mapping):
            logger.error(
                "agent.workspace.recovery_payload_invalid action_record_id=%s",
                row.get("id"),
            )
            continue
        metadata["recovered_after_restart"] = True
        row["metadata"] = metadata
        recoverable.append(row)
    return recoverable


def _session_index_row(
    paths: AgentSessionPaths,
    session_payload: dict[str, Any],
) -> dict[str, Any]:
    messages = _chat_rows(paths.messages_jsonl, limit=10_000)
    timeline = _tail_jsonl(paths.timeline_jsonl, limit=10_000)
    actions = _tail_jsonl(paths.actions_jsonl, limit=10_000)
    context_snapshots = load_workspace_context_snapshots(paths, limit=10_000)
    turn_records = load_workspace_turn_process_records(paths, limit=10_000)
    decision_records = load_workspace_decision_records(paths, limit=10_000)
    session_summary = _load_json_object(paths.session_summary_json)
    last_message = _last_row(messages)
    last_action = _last_row(actions)
    last_context_snapshot = _last_row(context_snapshots)
    last_turn = _last_row(turn_records)
    last_decision = _last_row(decision_records)
    updated_at = _latest_timestamp(
        session_payload.get("created_at"),
        last_message.get("created_at"),
        last_action.get("created_at"),
        _last_row(timeline).get("created_at"),
        last_context_snapshot.get("created_at"),
        last_turn.get("updated_at") or last_turn.get("created_at"),
        last_decision.get("created_at"),
    )
    return {
        "schema_version": 1,
        "indexed_at": _now_iso(),
        "session_id": str(session_payload.get("session_id") or paths.session_id),
        "session_dir": str(paths.session_dir),
        "created_at": str(session_payload.get("created_at") or ""),
        "updated_at": updated_at,
        "metadata": _jsonable_mapping(session_payload.get("metadata")),
        "message_count": len(messages),
        "timeline_count": len(timeline),
        "action_count": len(actions),
        "context_snapshot_count": len(context_snapshots),
        "turn_count": len(turn_records),
        "decision_count": len(decision_records),
        "last_message": _message_summary(last_message),
        "last_action": _action_summary(last_action),
        "last_context_snapshot": _context_snapshot_summary(last_context_snapshot),
        "last_turn": _turn_summary(last_turn),
        "last_decision": _decision_summary(last_decision),
        "session_summary": _session_summary_index(session_summary),
        "search_text": _session_search_text(
            session_payload=session_payload,
            messages=messages,
            timeline=timeline,
            actions=actions,
            context_snapshots=context_snapshots,
            turn_records=turn_records,
            decision_records=decision_records,
            session_summary=session_summary,
        ),
    }


def _last_row(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return rows[-1] if rows else {}


def _latest_timestamp(*values: Any) -> str:
    parsed: list[datetime] = []
    raw_values = [str(value or "") for value in values if str(value or "").strip()]
    for value in raw_values:
        try:
            item = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if item.tzinfo is None:
            item = item.replace(tzinfo=timezone.utc)
        parsed.append(item.astimezone(timezone.utc))
    if parsed:
        return max(parsed).isoformat(timespec="seconds")
    return raw_values[-1] if raw_values else ""


def _message_summary(row: dict[str, Any]) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "id": str(row.get("id") or ""),
        "role": str(row.get("role") or ""),
        "kind": str(row.get("kind") or ""),
        "content": _clip_text(row.get("content"), limit=240),
        "created_at": str(row.get("created_at") or ""),
    }


def _action_summary(row: dict[str, Any]) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "id": str(row.get("id") or ""),
        "action_kind": str(row.get("action_kind") or ""),
        "status": str(row.get("status") or ""),
        "summary": _clip_text(row.get("summary"), limit=240),
        "error_code": str(row.get("error_code") or ""),
        "created_at": str(row.get("created_at") or ""),
    }


def _context_snapshot_summary(row: dict[str, Any]) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "id": str(row.get("id") or ""),
        "source": str(row.get("source") or ""),
        "competence": str(row.get("competence") or ""),
        "subject_type": str(row.get("subject_type") or ""),
        "subject_id": str(row.get("subject_id") or ""),
        "project_path": str(row.get("project_path") or ""),
        "reason": str(row.get("reason") or ""),
        "created_at": str(row.get("created_at") or ""),
    }


def _turn_summary(row: dict[str, Any]) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "turn_id": str(row.get("turn_id") or ""),
        "title": _clip_text(row.get("title"), limit=160),
        "summary": _clip_text(row.get("summary"), limit=240),
        "status": str(row.get("status") or ""),
        "message_id": str(row.get("message_id") or ""),
        "action_id": str(row.get("action_id") or ""),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def _decision_summary(row: dict[str, Any]) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "id": str(row.get("id") or ""),
        "title": _clip_text(row.get("title"), limit=160),
        "decision": _clip_text(row.get("decision"), limit=240),
        "status": str(row.get("status") or ""),
        "message_id": str(row.get("message_id") or ""),
        "action_id": str(row.get("action_id") or ""),
        "created_at": str(row.get("created_at") or ""),
    }


def _session_summary_index(row: dict[str, Any]) -> dict[str, Any]:
    if not row:
        return {}
    return {
        "id": str(row.get("id") or ""),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
        "title": _clip_text(row.get("title"), limit=160),
        "summary": _clip_text(row.get("summary"), limit=320),
        "turn_count": int(row.get("turn_count") or 0),
        "action_count": int(row.get("action_count") or 0),
        "project_path": str(row.get("project_path") or ""),
        "dominant_role": str(row.get("dominant_role") or ""),
    }


def _session_search_text(
    *,
    session_payload: dict[str, Any],
    messages: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    context_snapshots: list[dict[str, Any]],
    turn_records: list[dict[str, Any]],
    decision_records: list[dict[str, Any]],
    session_summary: dict[str, Any],
) -> str:
    chunks = [
        _json_text(session_payload),
        _json_text(messages),
        _json_text(timeline),
        _json_text(actions),
        _json_text(context_snapshots),
        _json_text(turn_records),
        _json_text(decision_records),
        _json_text(session_summary),
    ]
    return "\n".join(chunk for chunk in chunks if chunk)


def _session_search_blob(row: dict[str, Any]) -> str:
    return (
        "\n".join(
            str(row.get(key) or "")
            for key in (
                "session_id",
                "session_dir",
                "created_at",
                "updated_at",
                "search_text",
            )
        )
    ).lower()


def _match_excerpt(blob: str, token: str) -> str:
    if not token:
        return ""
    index = blob.find(token)
    if index < 0:
        return ""
    start = max(0, index - 60)
    end = min(len(blob), index + len(token) + 120)
    return _clip_text(blob[start:end].replace("\n", " "), limit=220)


def _json_text(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


def _clip_text(value: Any, *, limit: int) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _jsonable_mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        try:
            value = dict(value or {})
        except Exception:
            return {}
    try:
        normalized = json.loads(
            json.dumps(value, ensure_ascii=False, default=str)
        )
    except Exception:
        return {}
    sanitized = _sanitize_preview_capabilities(normalized)
    return sanitized if isinstance(sanitized, dict) else {}


def _sanitize_preview_capabilities(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        preview_token = ""
        for key, item in value.items():
            normalized_key = str(key)
            if normalized_key == "preview_token":
                preview_token = str(item or "").strip()
                continue
            sanitized[normalized_key] = _sanitize_preview_capabilities(item)
        if preview_token:
            sanitized["preview_token_digest"] = (
                "sha256:"
                + hashlib.sha256(preview_token.encode("utf-8")).hexdigest()
            )
        return sanitized
    if isinstance(value, list):
        return [_sanitize_preview_capabilities(item) for item in value]
    return value


def _new_session_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"session_{ts}_{uuid4().hex[:10]}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
