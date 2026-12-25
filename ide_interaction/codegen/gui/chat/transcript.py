"""Codegen history and an adapter to the common chat presentation."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ui_common.agent_chat.transcript_view import ChatTranscriptView, TranscriptMessage


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str

    def as_dict(self) -> dict[str, Any]:
        return {"role": self.role, "content": self.content}


class ChatTranscript:
    def __init__(self):
        self._messages: list[ChatMessage] = []
        self._display_events: list[dict] = []

    @property
    def messages(self):
        return [message.as_dict() for message in self._messages]

    def clear(self):
        self._messages.clear()
        self._display_events.clear()

    def snapshot(self):
        return {"messages": self.messages, "events": [dict(event) for event in self._display_events]}

    def restore_snapshot(self, payload, view):
        restored_messages, restored_events = self._snapshot_state(payload)
        self._messages, self._display_events = restored_messages, restored_events
        self.retranslate_view(view)

    def validate_snapshot(self, payload):
        self._snapshot_state(payload)

    @staticmethod
    def _snapshot_state(payload):
        if not isinstance(payload, dict):
            raise ValueError("Invalid stored Code transcript.")
        messages, events = payload.get("messages"), payload.get("events")
        if not isinstance(messages, list) or not isinstance(events, list):
            raise ValueError("Invalid stored Code transcript.")
        restored_messages, restored_events = [], []
        for message in messages:
            if not isinstance(message, dict) or not all(isinstance(message.get(key), str) for key in ("role", "content")):
                raise ValueError("Invalid stored Code chat message.")
            restored_messages.append(ChatMessage(message["role"], message["content"]))
        for event in events:
            if (not isinstance(event, dict) or not all(isinstance(event.get(key), str) for key in ("label", "text", "kind"))
                    or not isinstance(event.get("meta"), dict)):
                raise ValueError("Invalid stored Code display event.")
            restored_events.append({key: event[key] for key in ("label", "text", "kind", "meta")})
        return restored_messages, restored_events

    def add(self, *, role: str, content: str):
        self._messages.append(ChatMessage(role, content))

    @staticmethod
    def _display_label(label):
        source = {
            "user": QT_TRANSLATE_NOOP("ChatTranscript", "Вы"), "builder": "Screph Code", "assistant": "Screph Code",
            "runtime": QT_TRANSLATE_NOOP("ChatTranscript", "Запуск"), "logs": QT_TRANSLATE_NOOP("ChatTranscript", "Логи"), "metrics": QT_TRANSLATE_NOOP(
                "ChatTranscript",
                "Метрики",
            ),
            "context": QT_TRANSLATE_NOOP("ChatTranscript", "Контекст"), "prompt": QT_TRANSLATE_NOOP("ChatTranscript", "Промпт"), "attachments": QT_TRANSLATE_NOOP(
                "ChatTranscript",
                "Вложения",
            ),
            "error": QT_TRANSLATE_NOOP("ChatTranscript", "Ошибка"), "system": QT_TRANSLATE_NOOP("ChatTranscript", "Система"), "llm": QT_TRANSLATE_NOOP(
                "ChatTranscript",
                "Модель и расход",
            ),
        }.get(str(label).lower(), str(label))
        return QCoreApplication.translate("ChatTranscript", source)

    @classmethod
    def _to_message(cls, index, event):
        label, text, kind = event["label"], event["text"], event["kind"]
        role = str(label).lower()
        details = "\n".join(f"{key}: {value}" for key, value in (event["meta"] or {}).items()
                            if key != "prepared_model")
        collapsed = role in {"runtime", "logs", "metrics", "context", "prompt", "llm"} or kind in {"tool_call", "task_update", "code_detail"}
        if role == "builder" and text.startswith("Builder:"):
            collapsed = True
        prepared_model = event["meta"].get("prepared_model")
        display_label = (QCoreApplication.translate("RecordedAgentDialog", "Заранее подготовленный ответ модели · {model}").format(
            model=prepared_model) if prepared_model else cls._display_label(label))
        return TranscriptMessage(
            id=f"codegen-{index}",
            role="error" if role == "error" or kind in {"agent_error", "tool_result_error"} else ("user" if role == "user" else "assistant"),
            label=display_label, content=text, details=details,
            collapsed=collapsed, markdown=not collapsed,
        )

    def append_to_view(self, view: ChatTranscriptView | None, *, label: str, text: str,
                       kind: str = "", meta: Mapping[str, object] | None = None):
        event = {"label": label, "text": str(text or ""), "kind": kind, "meta": dict(meta or {})}
        if kind == "tool_call" and self._display_events and self._display_events[-1]["kind"] == kind:
            previous = self._display_events[-1]
            previous["text"] += "\n" + event["text"]
            if view is not None:
                view.set_messages(self._project_messages())
            return
        self._display_events.append(event)
        if view is not None:
            view.set_messages(self._project_messages())

    def _project_messages(self):
        messages = []
        start = 0
        pending_ids = self._pending_question_ids()
        for index, event in enumerate(self._display_events):
            message = self._to_message(index, event)
            if message.role == "user":
                start = len(messages) + 1
            if event["kind"] == "final_answer":
                # Questions waiting for the user stay outside the folded trace.
                activity = tuple(item for item in messages[start:]
                                 if item.id not in pending_ids)
                messages[start:] = [item for item in messages[start:] if item not in activity]
                message = replace(message, activity=activity)
                start = len(messages) + 1
            messages.append(message)
        return messages

    def _pending_question_ids(self):
        resolved = {event["meta"].get("request_id") for event in self._display_events
                    if event["kind"] == "action_resolution"}
        return {f"codegen-{index}" for index, event in enumerate(self._display_events)
                if event["kind"] == "action_request" and event["meta"].get("request_id") not in resolved}

    def retranslate_view(self, view):
        view.set_messages(self._project_messages())
