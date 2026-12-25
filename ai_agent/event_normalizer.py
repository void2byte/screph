"""Normalize application events before they enter the agent runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4
from typing import Any, Mapping


@dataclass(frozen=True)
class AgentEvent:
    event_id: str
    timestamp: str
    kind: str
    source: str
    subject: str = ""
    project_ref: str = ""
    ui_ref: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)


def normalize_event(
    kind: str,
    source: str,
    payload: Mapping[str, Any] | None = None,
    *,
    subject: str = "",
    project_ref: str = "",
    ui_ref: str = "",
    metadata: Mapping[str, Any] | None = None,
    event_id: str = "",
    timestamp: str = "",
) -> AgentEvent:
    normalized_kind = str(kind or "").strip()
    normalized_source = str(source or "").strip()
    if not normalized_kind:
        raise ValueError("Agent event kind must not be empty")
    if not normalized_source:
        raise ValueError("Agent event source must not be empty")
    if payload is not None and not isinstance(payload, Mapping):
        raise TypeError("Agent event payload must be a mapping")
    if metadata is not None and not isinstance(metadata, Mapping):
        raise TypeError("Agent event metadata must be a mapping")
    return AgentEvent(
        event_id=str(event_id or uuid4()),
        timestamp=str(timestamp or _utc_now()),
        kind=normalized_kind,
        source=normalized_source,
        subject=str(subject or ""),
        project_ref=str(project_ref or ""),
        ui_ref=str(ui_ref or ""),
        payload=dict(payload or {}),
        metadata=dict(metadata or {}),
    )


def agent_event_to_payload(event: AgentEvent) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "timestamp": event.timestamp,
        "kind": event.kind,
        "source": event.source,
        "subject": event.subject,
        "project_ref": event.project_ref,
        "ui_ref": event.ui_ref,
        "payload": dict(event.payload or {}),
        "metadata": dict(event.metadata or {}),
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
