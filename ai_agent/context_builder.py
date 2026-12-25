"""Lightweight agent context builders."""

from __future__ import annotations

from typing import Any, Mapping

from .contracts import AgentContextSnapshot
from .event_normalizer import AgentEvent, agent_event_to_payload


def build_context_snapshot(
    *,
    source: str,
    competence: str = "agent",
    metadata: Mapping[str, Any] | None = None,
    subject_type: str = "",
    subject_id: str = "",
    project_path: str = "",
    session_id: str = "",
) -> AgentContextSnapshot:
    return AgentContextSnapshot(
        source=source,
        competence=competence,
        subject_type=subject_type,
        subject_id=subject_id,
        project_path=project_path,
        session_id=session_id,
        metadata=dict(metadata or {}),
    )


def build_context_snapshot_from_event(
    event: AgentEvent,
    *,
    competence: str = "",
    session_id: str = "",
    extra_metadata: Mapping[str, Any] | None = None,
) -> AgentContextSnapshot:
    if not isinstance(event, AgentEvent):
        raise TypeError("build_context_snapshot_from_event expects AgentEvent")
    inferred_competence = competence or _competence_from_event_kind(event.kind)
    metadata = {
        "agent_event": agent_event_to_payload(event),
        "event_kind": event.kind,
        "event_id": event.event_id,
        "ui_ref": event.ui_ref,
    }
    metadata.update(dict(extra_metadata or {}))
    subject_type, subject_id = _split_subject(event.subject)
    return build_context_snapshot(
        source=event.source,
        competence=inferred_competence,
        subject_type=subject_type,
        subject_id=subject_id,
        project_path=event.project_ref,
        session_id=session_id,
        metadata=metadata,
    )


def _competence_from_event_kind(kind: str) -> str:
    parts = str(kind or "").split(".")
    if len(parts) >= 3 and parts[0] == "agent":
        return parts[1] or "agent"
    if parts:
        return parts[0] or "agent"
    return "agent"


def _split_subject(subject: str) -> tuple[str, str]:
    text = str(subject or "").strip()
    if not text:
        return "", ""
    if ":" not in text:
        return "", text
    left, right = text.split(":", 1)
    return left.strip(), right.strip()
