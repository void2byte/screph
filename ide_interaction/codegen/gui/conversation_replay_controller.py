from __future__ import annotations

from PySide6.QtCore import QT_TRANSLATE_NOOP

from collections.abc import Callable
from typing import Any

from ..agent_core.conversation_replay import (
    CodegenConversationIdentity,
    CodegenConversationTurn,
    ConversationReplayError,
    current_codegen_conversation_identity,
    load_codegen_conversation_turns,
)
from .agent_activity_controller import AgentActivityController


class CodegenConversationReplayController:
    """Surfaces the selected engine's identity and recorded turn data."""

    def __init__(
        self,
        *,
        activity: AgentActivityController,
        translate: Callable[[str], str],
        append_chat: Callable[..., None],
        set_status: Callable[..., None],
        focus_composer: Callable[[], None],
        identity: CodegenConversationIdentity | None = None,
        turn_loader: Callable[..., tuple[CodegenConversationTurn, ...]] = (
            load_codegen_conversation_turns
        ),
    ) -> None:
        self.identity = identity or current_codegen_conversation_identity()
        self._activity = activity
        self._translate = translate
        self._append_chat = append_chat
        self._set_status = set_status
        self._focus_composer = focus_composer
        self._turn_loader = turn_loader
        self._identity_label = None

    def initialize(self, identity_label: object) -> None:
        self._identity_label = identity_label
        self.refresh_identity_label()

    def set_identity(self, identity: CodegenConversationIdentity) -> None:
        self.identity = identity
        self.refresh_identity_label()

    def refresh_identity_label(self) -> None:
        label = self._identity_label
        if label is None:
            return
        short_id = self.identity.conversation_id.split("-")[0]
        label.setText(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Диалог {backend}: {identity}')).format(
                backend={"codex": "Codex", "openhands": "OpenHands"}.get(
                    self.identity.backend, self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'не настроен'))), identity=short_id
            )
        )
        label.setToolTip(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Conversation ID: {conversation_id}\nPersistence: {persistence_dir}\nЖурнал Screph: {observability_dir}')).format(
                conversation_id=self.identity.conversation_id,
                persistence_dir=self.identity.persistence_dir,
                observability_dir=self.identity.observability_dir,
            )
        )

    def resume(self) -> None:
        self.identity.persistence_dir.mkdir(parents=True, exist_ok=True)
        self._append_chat(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Диалог')),
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Следующий запрос продолжит сохранённый диалог {identity}.')).format(identity=self.identity.conversation_id),
            kind="conversation_resume",
            meta={"conversation_id": self.identity.conversation_id},
        )
        self._set_status(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Сохранённый диалог готов к продолжению.')),
            color="green",
        )
        self._focus_composer()

    def replay_latest(self) -> bool:
        try:
            turns = self._turn_loader(self.identity, limit=50)
        except (ConversationReplayError, OSError, ValueError) as exc:
            self._append_chat(
                "Error",
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Не удалось прочитать журнал диалога: '))
                + str(exc),
                kind="conversation_replay_error",
            )
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Журнал диалога повреждён или недоступен.')),
                color="red",
            )
            return False
        if not turns:
            self._set_status(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'В сохранённом диалоге пока нет завершённых ходов.')),
                color="orange",
            )
            return False

        latest = turns[-1]
        payload = dict(latest.payload)
        steps = [
            dict(item)
            for item in list(payload.get("steps") or [])
            if isinstance(item, dict)
        ]
        timeline = [
            dict(item)
            for item in list(payload.get("timeline") or [])
            if isinstance(item, dict)
        ]
        self._activity.replace_plan_from_response("", steps=steps)
        self._activity.replace_steps(steps, reveal=bool(steps))

        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
        workspace_changes = list(payload.get("workspace_changes") or [])
        summary = self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Воспроизведён ход {turn_id}: {outcome}; шагов={steps}, событий={events}, изменений={changes}, токенов={tokens}.')).format(
            turn_id=str(payload.get("turn_id") or latest.path.stem),
            outcome=str(payload.get("outcome") or "unknown"),
            steps=len(steps),
            events=len(timeline),
            changes=len(workspace_changes),
            tokens=int(usage.get("total_tokens") or 0),
        )
        self._append_chat(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Журнал')),
            summary,
            kind="conversation_replay",
            meta={
                "conversation_id": self.identity.conversation_id,
                "turn_id": str(payload.get("turn_id") or ""),
                "artifact_path": str(latest.path),
            },
        )
        for entry in timeline[-12:]:
            event_summary = self._timeline_summary(entry)
            if not event_summary:
                continue
            self._append_chat(
                self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Журнал')),
                event_summary,
                kind="conversation_replay_event",
                meta={
                    "event_kind": str(entry.get("kind") or ""),
                    "tool_name": str(entry.get("tool_name") or ""),
                },
            )
        self._set_status(
            self._translate(QT_TRANSLATE_NOOP("CodegenWidget", 'Последний сохранённый ход воспроизведён.')),
            color="green",
        )
        return True

    @staticmethod
    def _timeline_summary(entry: dict[str, Any]) -> str:
        kind = str(entry.get("kind") or "event").strip()
        summary = str(
            entry.get("summary")
            or entry.get("message")
            or entry.get("tool_name")
            or ""
        ).strip()
        if not summary:
            return ""
        if len(summary) > 800:
            summary = summary[:800] + "…"
        return f"{kind}: {summary}"


__all__ = ["CodegenConversationReplayController"]
