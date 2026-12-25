"""The words for the state of a message, the same for a connected agent and for the Screph agent."""

from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import QCoreApplication

from ai_agent.conversations.message_log import ANSWERED, DELIVERED, QUEUED, RECEIVED, WITHDRAWN


def state_caption(state: str, *, sent_at: str, taken_at: str = "") -> str:
    """``taken_at`` is when the agent named the message or began its task."""
    if state == QUEUED:
        return " ".join(filter(None, (QCoreApplication.translate("ConnectedAgentChat", "в очереди"),
                                       age(datetime.fromisoformat(sent_at)))))
    if state == RECEIVED and taken_at:
        return QCoreApplication.translate("ConnectedAgentChat", "в работе с {time}").format(
            time=clock(datetime.fromisoformat(taken_at)))
    return {DELIVERED: QCoreApplication.translate("ConnectedAgentChat", "выдано"),
            RECEIVED: QCoreApplication.translate("ConnectedAgentChat", "получено"),
            ANSWERED: QCoreApplication.translate("ConnectedAgentChat", "отвечено"),
            WITHDRAWN: QCoreApplication.translate("ConnectedAgentChat", "отозвано")}[state]


def clock(moment: datetime) -> str:
    moment = moment.astimezone()
    return moment.strftime("%H:%M" if moment.date() == datetime.now().date() else "%d.%m %H:%M")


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


__all__ = ["age", "clock", "state_caption"]
