"""The words for the state of a message, the same for a connected agent and for the Screph agent."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from PySide6.QtCore import QCoreApplication

from ai_agent.conversations.message_log import ANSWERED, DELIVERED, QUEUED, RECEIVED, WITHDRAWN
from ui_common.agent_chat.rendering import TranscriptMessage

REVIEW = "review"  # the command of a message


def state_caption(state: str, *, sent_at: str, taken_at: str = "") -> str:
    """One word. ``taken_at`` is when the agent named the message or began its task."""
    if state == QUEUED:
        return " ".join(filter(None, (QCoreApplication.translate("ConnectedAgentChat", "ждёт"),
                                       age(datetime.fromisoformat(sent_at)))))
    if state == RECEIVED and taken_at:
        return QCoreApplication.translate("ConnectedAgentChat", "делает")
    return {DELIVERED: QCoreApplication.translate("ConnectedAgentChat", "передано"),
            RECEIVED: QCoreApplication.translate("ConnectedAgentChat", "передано"),
            ANSWERED: QCoreApplication.translate("ConnectedAgentChat", "готово"),
            WITHDRAWN: QCoreApplication.translate("ConnectedAgentChat", "отозвано")}[state]


def short_name(name: str, limit: int) -> str:
    """The name of a chat may be a whole sentence."""
    name = " ".join(name.split())
    return name if len(name) <= limit else name[:limit - 1].rstrip() + "…"


def with_review(message: TranscriptMessage, review) -> TranscriptMessage:
    """Under the answer about the work: the way to what it has just made and changed."""
    if review is None or not review.fresh:
        return message
    caption = QCoreApplication.translate("ConnectedAgentChat", "Проверить: {count}")
    return replace(message, actions=(*message.actions, (caption.format(count=len(review.fresh)), REVIEW)))


def clock(moment: datetime) -> str:
    moment = moment.astimezone()
    return moment.strftime("%H:%M" if moment.date() == datetime.now().date() else "%d.%m %H:%M")


def day_or_time(moment: datetime) -> str:
    """As ``clock``, with the year alone for a moment of another one."""
    local = moment.astimezone()
    return clock(moment) if local.year == datetime.now().year else local.strftime("%d.%m.%Y")


def age(moment: datetime) -> str:
    """Nothing for less than a minute."""
    minutes = int((datetime.now(timezone.utc) - moment.astimezone()).total_seconds() // 60)
    if minutes < 1:
        return ""
    if minutes < 60:
        return QCoreApplication.translate("ConnectedAgentChat", "{count} мин").format(count=minutes)
    if minutes < 48 * 60:
        return QCoreApplication.translate("ConnectedAgentChat", "{count} ч").format(count=minutes // 60)
    return QCoreApplication.translate("ConnectedAgentChat", "{count} дн").format(count=minutes // 1440)


__all__ = ["REVIEW", "age", "clock", "day_or_time", "short_name", "state_caption", "with_review"]
