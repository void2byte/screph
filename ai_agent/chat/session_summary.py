"""Deterministic agent session summaries."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .workspace_store import AgentWorkspaceStore
from utils.file_publication import write_text_atomic


@dataclass(frozen=True)
class AgentSessionSummary:
    id: str
    session_id: str
    title: str
    summary: str
    project_path: str = ""
    dominant_role: str = "agent"
    surfaces: tuple[str, ...] = ()
    competences: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    turn_count: int = 0
    message_count: int = 0
    timeline_count: int = 0
    action_count: int = 0
    context_snapshot_count: int = 0
    artifact_ref_count: int = 0
    last_user_message: str = ""
    last_assistant_message: str = ""
    last_action_summary: str = ""
    recent_action_kinds: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": str(self.id or ""),
            "session_id": str(self.session_id or ""),
            "title": str(self.title or ""),
            "summary": str(self.summary or ""),
            "project_path": str(self.project_path or ""),
            "dominant_role": str(self.dominant_role or "agent"),
            "surfaces": list(self.surfaces or ()),
            "competences": list(self.competences or ()),
            "roles": list(self.roles or ()),
            "turn_count": int(self.turn_count or 0),
            "message_count": int(self.message_count or 0),
            "timeline_count": int(self.timeline_count or 0),
            "action_count": int(self.action_count or 0),
            "context_snapshot_count": int(self.context_snapshot_count or 0),
            "artifact_ref_count": int(self.artifact_ref_count or 0),
            "last_user_message": str(self.last_user_message or ""),
            "last_assistant_message": str(self.last_assistant_message or ""),
            "last_action_summary": str(self.last_action_summary or ""),
            "recent_action_kinds": list(self.recent_action_kinds or ()),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
            "updated_at": str(self.updated_at or ""),
        }


def build_workspace_session_summary(
    store: AgentWorkspaceStore,
    *,
    messages: Sequence[Mapping[str, Any]] | None = None,
    message_limit: int = 200,
    action_limit: int = 200,
    timeline_limit: int = 400,
    context_snapshot_limit: int = 100,
) -> AgentSessionSummary:
    if messages is None:
        messages = store.load_messages(limit=max(1, int(message_limit)))
    actions = store.load_actions(limit=max(1, int(action_limit)))
    timeline = store.load_timeline(limit=max(1, int(timeline_limit)))
    snapshots = store.load_context_snapshots(limit=max(1, int(context_snapshot_limit)))
    artifact_refs = store.load_artifact_refs(limit=1_000)
    # A continuation can run while the preceding turn publishes its summary.
    # The session owns identity and creation time, even on the first turn.
    session_payload = _load_json_object(store.paths.session_json)
    now = _now_iso()
    all_roles = _roles_from_rows(messages=messages, timeline=timeline)
    roles = _unique_ordered(all_roles)
    competences = _unique_ordered(
        str(row.get("competence") or "")
        for row in [*timeline, *actions, *snapshots]
        if str(row.get("competence") or "").strip()
    )
    surfaces = _unique_ordered(
        str(row.get("surface") or "")
        for row in [*timeline, *actions]
        if str(row.get("surface") or "").strip()
    )
    last_user = _last_message(messages, "user")
    last_assistant = _last_message(messages, "assistant")
    task_memory = store.load_task_memory()
    last_action = actions[-1] if actions else {}
    recent_action_kinds = tuple(
        _unique_ordered(
            str(row.get("action_kind") or "")
            for row in actions[-8:]
            if str(row.get("action_kind") or "").strip()
        )
    )
    dominant_role = _dominant(all_roles)
    project_path = _project_path(
        session_payload=session_payload,
        messages=messages,
        timeline=timeline,
        actions=actions,
        snapshots=snapshots,
    )
    title = _title_for_summary(last_user, session_id=store.session_id)
    summary = _summary_text(
        last_user=last_user,
        last_assistant=last_assistant,
        last_action=last_action,
        dominant_role=dominant_role,
        action_count=len(actions),
    )
    return AgentSessionSummary(
        id=f"summary_{store.session_id}",
        session_id=store.session_id,
        title=title,
        summary=summary,
        project_path=project_path,
        dominant_role=dominant_role or "agent",
        surfaces=tuple(surfaces),
        competences=tuple(competences),
        roles=tuple(roles),
        turn_count=sum(1 for row in messages if str(row.get("role") or "") == "user"),
        message_count=len(messages),
        timeline_count=len(timeline),
        action_count=len(actions),
        context_snapshot_count=len(snapshots),
        artifact_ref_count=len(artifact_refs),
        last_user_message=_clip(_message_content(last_user), limit=500),
        last_assistant_message=_clip(_message_content(last_assistant), limit=500),
        last_action_summary=_clip(str(last_action.get("summary") or ""), limit=500),
        recent_action_kinds=recent_action_kinds,
        metadata={
            "builder": "deterministic_workspace_summary",
            "session_metadata": _mapping(session_payload.get("metadata")),
            "role_counts": dict(Counter(all_roles)),
            "task_memory": task_memory,
        },
        created_at=str(session_payload.get("created_at") or now),
        updated_at=now,
    )


def write_workspace_session_summary(
    store: AgentWorkspaceStore,
) -> AgentSessionSummary:
    summary = build_workspace_session_summary(store)
    payload = summary.as_dict()
    store.paths.session_summary_json.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(store.paths.session_summary_json,
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        overwrite=True,
    )
    write_text_atomic(store.paths.session_summary_md,
        render_workspace_session_summary_markdown(summary),
        overwrite=True,
    )
    store.publish_session_index()
    return summary


def render_workspace_session_summary_markdown(
    summary: AgentSessionSummary,
) -> str:
    payload = summary.as_dict()
    lines = [
        f"# {payload['title'] or payload['session_id']}",
        "",
        payload["summary"],
        "",
        f"- Session: `{payload['session_id']}`",
        f"- Dominant role: `{payload['dominant_role']}`",
        f"- Project: `{payload['project_path']}`" if payload["project_path"] else "- Project: none",
        f"- Turns: {payload['turn_count']}",
        f"- Messages: {payload['message_count']}",
        f"- Actions: {payload['action_count']}",
        f"- Context snapshots: {payload['context_snapshot_count']}",
        f"- Artifact refs: {payload['artifact_ref_count']}",
    ]
    if payload["recent_action_kinds"]:
        lines.append("- Recent actions: " + ", ".join(payload["recent_action_kinds"]))
    return "\n".join(lines).rstrip() + "\n"


def compact_session_summary(summary: AgentSessionSummary | Mapping[str, Any]) -> dict[str, Any]:
    # Full task memory is an explicit continuation input owned by TaskState.
    # Replaying it through every session summary duplicates active constraints
    # and can make a large rejected task block all subsequent requests.
    payload = summary.as_dict() if isinstance(summary, AgentSessionSummary) else _mapping(summary)
    return {
        "id": str(payload.get("id") or ""),
        "session_id": str(payload.get("session_id") or ""),
        "title": _clip(payload.get("title"), limit=160),
        "summary": _clip(payload.get("summary"), limit=320),
        "project_path": str(payload.get("project_path") or ""),
        "dominant_role": str(payload.get("dominant_role") or ""),
        "turn_count": int(payload.get("turn_count") or 0),
        "message_count": int(payload.get("message_count") or 0),
        "action_count": int(payload.get("action_count") or 0),
        "context_snapshot_count": int(payload.get("context_snapshot_count") or 0),
        "artifact_ref_count": int(payload.get("artifact_ref_count") or 0),
        "updated_at": str(payload.get("updated_at") or ""),
    }


def _roles_from_rows(
    *,
    messages: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
) -> list[str]:
    roles: list[str] = []
    for row in timeline:
        role = str(row.get("role_used") or "").strip()
        if role:
            roles.append(role)
    for row in messages:
        metadata = _mapping(row.get("metadata"))
        agent_role = _mapping(metadata.get("agent_role"))
        role = str(agent_role.get("key") or metadata.get("role_used") or "").strip()
        if role:
            roles.append(role)
    return roles


def _dominant(values: list[str] | tuple[str, ...]) -> str:
    cleaned = [value for value in values if str(value or "").strip()]
    if not cleaned:
        return ""
    counts = Counter(cleaned)
    return counts.most_common(1)[0][0]


def _unique_ordered(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _last_message(rows: list[dict[str, Any]], role: str) -> dict[str, Any]:
    for row in reversed(rows):
        if str(row.get("role") or "") == role:
            return row
    return {}


def _message_content(row: Mapping[str, Any]) -> str:
    return str(row.get("content") or "").strip()


def _title_for_summary(row: Mapping[str, Any], *, session_id: str) -> str:
    content = _message_content(row)
    if content:
        return _clip(content, limit=80)
    return f"Agent session {session_id}"


def _summary_text(
    *,
    last_user: Mapping[str, Any],
    last_assistant: Mapping[str, Any],
    last_action: Mapping[str, Any],
    dominant_role: str,
    action_count: int,
) -> str:
    parts = []
    user_text = _clip(_message_content(last_user), limit=180)
    agent_text = _clip(_message_content(last_assistant), limit=180)
    action_text = _clip(str(last_action.get("summary") or ""), limit=180)
    if user_text:
        parts.append(f"Last user task: {user_text}")
    if agent_text:
        parts.append(f"Last agent answer: {agent_text}")
    if action_text:
        parts.append(f"Last action: {action_text}")
    role = dominant_role or "agent"
    parts.append(f"Role: {role}. Actions recorded: {action_count}.")
    return " ".join(parts)


def _project_path(
    *,
    session_payload: Mapping[str, Any],
    messages: list[dict[str, Any]],
    timeline: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
) -> str:
    candidates: list[Any] = [
        _mapping(session_payload.get("metadata")).get("project_path"),
    ]
    for row in [*messages, *timeline, *actions]:
        candidates.append(_mapping(row.get("metadata")).get("project_path"))
        candidates.append(row.get("project_path"))
    for row in snapshots:
        candidates.append(row.get("project_path"))
    for value in candidates:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _load_json_object(path: Any) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _clip(value: Any, *, limit: int) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
