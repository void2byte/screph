"""Proactive hint popup for the built-in agent."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QPoint, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ai_agent.context_builder import build_context_snapshot_from_event
from ai_agent.contracts import AgentContextSnapshot
from ai_agent.hints import AgentHintCandidate
from ai_agent.ui.workspace import open_agent_workspace

logger = logging.getLogger(__name__)

DEFAULT_AUTO_POPUP_MIN_PRIORITY = 50
DEFAULT_AUTO_POPUP_COOLDOWN_SECONDS = 30
DEFAULT_AUTO_POPUP_SNOOZE_MINUTES = 10


class AgentProactiveHintPopup(QFrame):
    """Small non-executing popup for runtime proactive hints."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        runtime: Any | None = None,
        anchor_widget: QWidget | None = None,
    ) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint,
        )
        self.setObjectName("agent_proactive_hint_popup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setMinimumWidth(340)
        self.setMaximumWidth(460)
        self._runtime: Any | None = None
        self._anchor_widget = anchor_widget
        self._hint: AgentHintCandidate | None = None
        self._dismissed_hint_ids: set[str] = set()
        self._last_shown_at_monotonic = 0.0
        self._snoozed_until_monotonic = 0.0
        self._runtime_listener: Callable[[], None] = self._on_runtime_changed

        self.title_label = QLabel(self)
        self.meta_label = QLabel(self)
        self.answer_label = QLabel(self)
        self.answer_label.setWordWrap(True)
        self.meta_label.setTextInteractionFlags(
            self.meta_label.textInteractionFlags()
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.open_btn = QPushButton(self)
        self.snooze_btn = QPushButton(self)
        self.dismiss_btn = QPushButton(self)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.dismiss_btn)
        row.addWidget(self.snooze_btn)
        row.addWidget(self.open_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)
        layout.addWidget(self.title_label)
        layout.addWidget(self.meta_label)
        layout.addWidget(self.answer_label)
        layout.addLayout(row)

        self.open_btn.clicked.connect(self.open_workspace)
        self.snooze_btn.clicked.connect(self.snooze_current)
        self.dismiss_btn.clicked.connect(self.dismiss_current)
        self.retranslate_ui()
        self.bind_runtime(runtime)

    def retranslate_ui(self) -> None:
        self.title_label.setText(self.tr("Подсказка агента"))
        self.open_btn.setText(self.tr("Workspace"))
        self.snooze_btn.setText(self.tr("Отложить"))
        self.dismiss_btn.setText(self.tr("Скрыть"))

    def bind_runtime(self, runtime: Any | None) -> None:
        self.unbind_runtime()
        self._runtime = runtime
        if runtime is not None:
            add_listener = getattr(runtime, "add_hint_queue_listener", None)
            if callable(add_listener):
                add_listener(self._runtime_listener)
        self.schedule_refresh()

    def unbind_runtime(self) -> None:
        runtime = self._runtime
        if runtime is not None:
            remove_listener = getattr(runtime, "remove_hint_queue_listener", None)
            if callable(remove_listener):
                remove_listener(self._runtime_listener)
        self._runtime = None

    def closeEvent(self, event) -> None:
        self.unbind_runtime()
        super().closeEvent(event)

    def schedule_refresh(self) -> None:
        QTimer.singleShot(0, self.show_next_hint_if_allowed)

    def show_next_hint_if_allowed(self) -> bool:
        runtime = self._runtime
        if runtime is None or not _runtime_allows_proactive_popup(runtime):
            self.hide()
            return False
        hint = self._next_hint(runtime)
        if hint is None:
            self.hide()
            return False
        if self._snoozed_until_monotonic > time.monotonic():
            self.hide()
            return False
        if (
            self._hint is not None
            and self._hint.hint_id == hint.hint_id
            and self.isVisible()
        ):
            return True
        if self.isVisible():
            return True
        if not _runtime_cooldown_elapsed(runtime, self._last_shown_at_monotonic):
            return False
        self._hint = hint
        self._render_hint(hint)
        self._show_near_anchor()
        self._last_shown_at_monotonic = time.monotonic()
        return True

    def dismiss_current(self) -> None:
        if self._hint is not None:
            self._dismissed_hint_ids.add(self._hint.hint_id)
        self._hint = None
        self.hide()

    def snooze_current(self) -> None:
        self._snoozed_until_monotonic = time.monotonic() + (
            _runtime_snooze_minutes(self._runtime) * 60
        )
        self._hint = None
        self.hide()

    def open_workspace(self) -> None:
        hint = self._hint
        runtime = self._runtime
        if hint is None or runtime is None:
            return
        try:
            open_agent_workspace(
                self.parent() or self._anchor_widget,
                runtime=runtime,
                initial_task=_chat_task_from_hint(hint),
                context=_context_from_hint(runtime, hint),
                submit_initial_task=False,
            )
            self.hide()
        except Exception as exc:
            logger.exception("agent.proactive_popup.workspace_open_failed")
            self.answer_label.setText(
                self.tr("Не удалось открыть рабочее окно агента: {error}").format(
                    error=exc
                )
            )

    def _on_runtime_changed(self) -> None:
        self.schedule_refresh()

    def _next_hint(self, runtime: Any) -> AgentHintCandidate | None:
        pending_hints = getattr(runtime, "pending_hints", None)
        if not callable(pending_hints):
            raise RuntimeError("Agent runtime does not expose pending_hints")
        hints = [
            hint
            for hint in tuple(pending_hints(limit=50))
            if isinstance(hint, AgentHintCandidate)
            and hint.hint_id not in self._dismissed_hint_ids
            and int(hint.priority) >= _runtime_min_priority(runtime)
        ]
        if not hints:
            return None
        hints.sort(
            key=lambda item: (
                int(item.priority),
                str(item.last_seen_at or item.created_at),
            ),
            reverse=True,
        )
        return hints[0]

    def _render_hint(self, hint: AgentHintCandidate) -> None:
        count = max(1, int(hint.occurrence_count))
        meta = self.tr("{category} | priority={priority} | count={count}").format(
            category=hint.category or "general",
            priority=int(hint.priority),
            count=count,
        )
        digest = _runtime_pending_hint_digest(self._runtime)
        if int(digest.get("total") or 0) > 1:
            meta = (
                meta
                + " | "
                + self.tr("queue={total}; escalated={escalated}").format(
                    total=int(digest.get("total") or 0),
                    escalated=int(digest.get("escalated_count") or 0),
                )
            )
        self.meta_label.setText(meta)
        answer = (
            hint.response.answer
            or self.tr("Агент подготовил подсказку для текущего события.")
        )
        if count > 1:
            answer = self.tr(
                "Событие повторилось {count} раз. {answer}"
            ).format(count=count, answer=answer)
        self.answer_label.setText(answer)

    def _show_near_anchor(self) -> None:
        anchor = self._anchor_widget
        self.adjustSize()
        if anchor is not None:
            pos = anchor.mapToGlobal(QPoint(0, anchor.height()))
            self.move(pos)
        self.show()
        self.raise_()


def _runtime_allows_proactive_popup(runtime: Any) -> bool:
    settings_access = getattr(runtime, "settings_access", None)
    load = getattr(settings_access, "load", None)
    if not callable(load):
        raise RuntimeError("Agent runtime does not expose settings_access.load")
    settings = load()
    return bool(
        getattr(settings, "enabled", False)
        and getattr(settings, "proactive_enabled", False)
    )


def _runtime_min_priority(runtime: Any) -> int:
    settings_access = getattr(runtime, "settings_access", None)
    load = getattr(settings_access, "load", None)
    if not callable(load):
        raise RuntimeError("Agent runtime does not expose settings_access.load")
    settings = load()
    try:
        return max(
            0,
            min(
                100,
                int(
                    getattr(
                        settings,
                        "proactive_min_priority",
                        DEFAULT_AUTO_POPUP_MIN_PRIORITY,
                    )
                ),
            ),
        )
    except Exception:
        logger.warning(
            "agent.proactive_popup.invalid_min_priority",
            exc_info=True,
        )
        return DEFAULT_AUTO_POPUP_MIN_PRIORITY


def _runtime_cooldown_seconds(runtime: Any) -> int:
    settings_access = getattr(runtime, "settings_access", None)
    load = getattr(settings_access, "load", None)
    if not callable(load):
        raise RuntimeError("Agent runtime does not expose settings_access.load")
    settings = load()
    try:
        return max(
            1,
            int(
                getattr(
                    settings,
                    "proactive_cooldown_seconds",
                    DEFAULT_AUTO_POPUP_COOLDOWN_SECONDS,
                )
            ),
        )
    except Exception:
        logger.warning(
            "agent.proactive_popup.invalid_cooldown_seconds",
            exc_info=True,
        )
        return DEFAULT_AUTO_POPUP_COOLDOWN_SECONDS


def _runtime_snooze_minutes(runtime: Any | None) -> int:
    if runtime is None:
        return DEFAULT_AUTO_POPUP_SNOOZE_MINUTES
    settings_access = getattr(runtime, "settings_access", None)
    load = getattr(settings_access, "load", None)
    if not callable(load):
        raise RuntimeError("Agent runtime does not expose settings_access.load")
    settings = load()
    try:
        return max(
            1,
            int(
                getattr(
                    settings,
                    "proactive_snooze_minutes",
                    DEFAULT_AUTO_POPUP_SNOOZE_MINUTES,
                )
            ),
        )
    except Exception:
        logger.warning(
            "agent.proactive_popup.invalid_snooze_minutes",
            exc_info=True,
        )
        return DEFAULT_AUTO_POPUP_SNOOZE_MINUTES


def _runtime_pending_hint_digest(runtime: Any | None) -> dict[str, Any]:
    if runtime is None:
        return {}
    pending_hint_digest = getattr(runtime, "pending_hint_digest", None)
    if not callable(pending_hint_digest):
        return {}
    try:
        digest = pending_hint_digest()
    except Exception:
        logger.exception("agent.proactive_popup.pending_hint_digest_failed")
        return {}
    if isinstance(digest, dict):
        return digest
    logger.warning(
        "agent.proactive_popup.invalid_pending_hint_digest",
        extra={"digest_type": type(digest).__name__},
    )
    return {}


def _runtime_cooldown_elapsed(runtime: Any, last_shown_at: float) -> bool:
    if float(last_shown_at or 0.0) <= 0.0:
        return True
    return (time.monotonic() - float(last_shown_at)) >= _runtime_cooldown_seconds(
        runtime
    )


def _context_from_hint(
    runtime: Any,
    hint: AgentHintCandidate,
) -> AgentContextSnapshot:
    recent_events = getattr(runtime, "recent_events", None)
    if callable(recent_events):
        for event in reversed(tuple(recent_events(limit=100))):
            if getattr(event, "event_id", "") == hint.event_id:
                return build_context_snapshot_from_event(
                    event,
                    extra_metadata={
                        "entrypoint": "proactive_popup",
                        "hint_id": hint.hint_id,
                    },
                )
    from ai_agent.context_builder import build_context_snapshot

    return build_context_snapshot(
        source=hint.source or "agent",
        competence=hint.category or "agent",
        subject_type="event",
        subject_id=hint.event_kind or hint.event_id,
        metadata={
            "entrypoint": "proactive_popup",
            "hint_id": hint.hint_id,
            "event_id": hint.event_id,
            "event_kind": hint.event_kind,
        },
    )


def _chat_task_from_hint(hint: AgentHintCandidate) -> str:
    lines = [
        QCoreApplication.translate(
            "AgentMessages",
            "Разбери подсказку агента и предложи следующий шаг.",
        ),
        "",
        f"event: {hint.event_kind or hint.event_id}",
    ]
    if hint.source:
        lines.append(f"source: {hint.source}")
    if hint.response.answer:
        lines.extend(["", QCoreApplication.translate("AgentMessages", "Подсказка:"), hint.response.answer])
    actions = tuple(hint.response.proposed_actions or ())
    if actions:
        lines.extend(["", QCoreApplication.translate("AgentMessages", "Предложенные действия:")])
        for action in actions:
            kind = str(getattr(action, "kind", "") or "").strip()
            title = str(
                getattr(action, "human_title", "")
                or getattr(action, "human_summary", "")
                or ""
            ).strip()
            lines.append(f"- {kind}: {title}" if title else f"- {kind}")
    return "\n".join(lines)
