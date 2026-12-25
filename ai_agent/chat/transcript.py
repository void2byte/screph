"""Project message projection for the shared chat transcript."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QCoreApplication, QUrl

from ai_agent.chat.demo_links import scenario_id_from_url
from ai_agent.chat.history_frame_link import frame_label, frame_url
from ui_common.agent_chat.transcript_view import TranscriptMessage


_DETAIL_KEYS = (
    "surface",
    "competence",
    "code",
    "provider",
    "profile_id",
    "model",
    "total_tokens",
    "cost_usd",
    "latency_ms",
    "streaming_state",
)


def allows_demonstration_link(url: str) -> bool:
    """Only catalogued, canonical local demo URLs may become active links."""
    return bool(scenario_id_from_url(QUrl(url)))


def transcript_messages(messages: Sequence[Mapping[str, Any]]) -> list[TranscriptMessage]:
    """Keep conversation text prominent and move diagnostics into details."""
    result: list[TranscriptMessage] = []
    for index, message in enumerate(messages):
        if not isinstance(message, Mapping):
            continue
        role = str(message.get("role") or "assistant").strip().lower()
        kind = str(message.get("kind") or "message").strip().lower()
        if kind == "error":
            role = "error"
        content = str(message.get("content") or "")
        if not content:
            content = QCoreApplication.translate("AgentTranscriptRenderer", "[empty]")
        details = _message_details(message)
        metadata = message.get("metadata") or {}
        if isinstance(metadata, Mapping):
            links = {frame_url(frame): frame_label(frame) for frame in metadata.get("history_frames", ())
                     if frame_url(frame)}
            for url, label in links.items():
                content += f"\n\n[{label}]({url})"
        result.append(
            TranscriptMessage(
                id=str(message.get("id") or f"message-{index}"),
                role=role,
                label=_role_label(role),
                content=content,
                details=details,
                collapsed=False,
                markdown=role == "assistant",
            )
        )
    # A task can span many confirmation/resume turns. Only the final model
    # response closes its visible activity, never an intermediate proposal.
    projected: list[TranscriptMessage] = []
    segment_start = 0
    written_meanwhile: set[str] = set()  # messages to a task that is at work: they do not begin another segment
    for message, rendered in zip((m for m in messages if isinstance(m, Mapping)), result):
        metadata = message.get("metadata") or {}
        if rendered.role == "user" and isinstance(metadata, Mapping) and metadata.get("late"):
            written_meanwhile.add(rendered.id)
        elif rendered.role == "user" and (not isinstance(metadata, Mapping)
                                        or metadata.get("input_channel") != "question_response"):
            segment_start = len(projected) + 1
        memory = (metadata.get("task_memory") or {}) if isinstance(metadata, Mapping) else {}
        phase = memory.get("phase") if isinstance(memory, Mapping) else None
        activity_text = metadata.get("activity_text") if isinstance(metadata, Mapping) else None
        activity = ()
        if isinstance(activity_text, str) and activity_text.strip():
            activity = (TranscriptMessage(
                id=rendered.id + "-progress", role="assistant",
                label=QCoreApplication.translate("AgentTranscriptRenderer", "Ход работы"),
                content=activity_text,
            ),)
        if rendered.role == "assistant" and phase in {"completed", "failed", "cancelled", "blocked"}:
            segment = projected[segment_start:]
            activity = tuple(part for item in segment if item.id not in written_meanwhile
                             for part in (*item.activity, replace(item, activity=()))) + activity
            projected[segment_start:] = [item for item in segment if item.id in written_meanwhile]
            # A later standalone action must not be folded into a finished task.
            segment_start = len(projected) + 1
        rendered = replace(rendered, activity=activity)
        projected.append(rendered)
    return projected


def _role_label(role: str) -> str:
    labels = {
        "user": QCoreApplication.translate("AgentTranscriptRenderer", "Вы"),
        "assistant": QCoreApplication.translate("AgentTranscriptRenderer", "Агент"),
        "system": QCoreApplication.translate("AgentTranscriptRenderer", "Система"),
        "error": QCoreApplication.translate("AgentTranscriptRenderer", "Ошибка"),
    }
    return labels.get(role, role or QCoreApplication.translate("AgentTranscriptRenderer", "Сообщение"))


def _message_details(message: Mapping[str, Any]) -> str:
    lines = []
    created_at = str(message.get("created_at") or "").strip()
    if created_at:
        lines.append(created_at)
    metadata = message.get("metadata")
    if isinstance(metadata, Mapping):
        for key in _DETAIL_KEYS:
            value = str(metadata.get(key) or "").strip()
            if value:
                lines.append(f"{key}={value}")
    return "\n".join(lines)
