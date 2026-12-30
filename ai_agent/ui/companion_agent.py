"""Whom the character on the Canvas stands for. Its state is a row of the list «Агенты», not a second account."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from .agent_messages import AgentMessages, MessageRecipient, SentMessage
from .agent_roster import (
    AWAY, FAILED, SCREPH, SETTINGS, STOPPED, WAITS, WORKS, AgentRoster, AgentRow, dialogue_key)


def connected_agent(messages: AgentMessages, key: str) -> MessageRecipient | None:
    """By its dialogue, or by its connection while it has none: the first message begins one."""
    kind, _, code = key.partition(":")
    if kind != "agent" or not code:
        return None
    return next((agent for name in ("conversation_id", "session") for agent in messages.connected
                 if getattr(agent, name) == code), None)


def agent_row(roster: AgentRoster, messages: AgentMessages, key: str) -> AgentRow | None:
    """The list leaves out a quiet dialogue of the Screph agent and a connected agent that has gone."""
    rows = {row.key: row for row in roster.rows}
    if key in rows:
        return rows[key]
    if key.partition(":")[0] == SCREPH:
        return rows.get(SCREPH)
    agent = connected_agent(messages, key)
    if agent is None:
        return None
    return rows.get(dialogue_key(agent.session, agent.conversation_id or agent.session)) or AgentRow(
        key, AWAY, agent.name, " · ".join(dict.fromkeys(filter(None, (agent.name, agent.agent, agent.title)))),
        agent.hint, program=agent.agent if agent.chat_name else "",
        open=lambda window: roster.open_connected(agent, window, lambda _number: None))


def state_words(row: AgentRow, agent: MessageRecipient | None) -> str:
    """What the agent does and when it reads a message. ``agent``: only a connected one."""
    if agent is not None and row.group == AWAY:
        return agent.hint
    if agent is not None and row.group == WORKS:
        return f"{row.detail} · {agent.hint}"
    return row.detail


def row_sign(row: AgentRow | None) -> str:
    """``asks``, ``failed``, ``works``, ``away``, ``stopped``, ``answered``; nothing for a free agent."""
    if row is None:
        return ""
    if row.group == WAITS:
        return "failed" if row.state == FAILED else "asks"
    if row.group in (WORKS, AWAY):
        return row.group
    if row.state == STOPPED:
        return "stopped"
    return "answered" if row.new_answer else ""


class CompanionAgent(QObject):
    """One agent. After the person has chosen it or written to it, only the person changes it."""

    changed = Signal()

    def __init__(self, places, view) -> None:
        super().__init__(view)
        chat = places.companion_conversation()
        self._places, self._view = places, view
        self._roster, self._messages = chat.roster, chat.messages
        self._choice = ""
        self.key, self.row = "", None
        view.agent_chosen.connect(self._choose)
        view.anchors_changed.connect(self.refresh)
        self._roster.changed.connect(self.refresh)
        self._messages.done.connect(self._sent)
        self.refresh()

    @property
    def sign(self) -> str:
        return row_sign(self.row)

    @property
    def words(self) -> str:
        """The same for the pointer and for a screen reader."""
        if self.row is None:
            return ""
        state = state_words(self.row, connected_agent(self._messages, self.key))
        if self.row.new_answer:
            state = QCoreApplication.translate("AgentList", "новый ответ · {detail}").format(detail=state)
        return f"{self.row.title}\n{state}"

    def look_again(self) -> None:
        """The person is about to read how long the agent has been at it."""
        self._roster.schedule()

    @Slot(str)
    def _choose(self, key: str) -> None:
        self._choice = key
        self.refresh()

    @Slot(int, object)
    def _sent(self, _ticket: int, result: object) -> None:
        if isinstance(result, SentMessage):  # from any window: writing to an agent is a choice as well
            to = result.recipient
            self._choose(dialogue_key(to.conversation_id, "" if to.own else to.conversation_id))

    @Slot()
    def refresh(self) -> None:
        key, row = self._find()
        changed = (key, row) != (self.key, self.row)
        self.key, self.row = key, row
        if changed:
            self.changed.emit()

    def _find(self) -> tuple[str, AgentRow | None]:
        for key in (self._choice, self._view.shown_key()):
            if key and (row := agent_row(self._roster, self._messages, key)) is not None:
                return key, row
        rows = {row.key: row for row in self._roster.rows if not row.parent and row.command != SETTINGS
                and row.key.partition(":")[0] in ("agent", SCREPH)}
        last = max((agent for agent in (*self._messages.connected, self._messages.last(self._places.workspace))
                    if agent is not None and agent.written_at), key=lambda agent: agent.written_at, default=None)
        if last is not None:
            key = dialogue_key(last.conversation_id, "" if last.own else last.conversation_id)
            if row := rows.get(key) or (rows.get(SCREPH) if last.own else None):
                return key, row
        dialogues = [row for key, row in rows.items() if ":" in key]
        own = [row for key, row in rows.items() if key.partition(":")[0] == SCREPH]
        row = next(iter(dialogues if len(dialogues) == 1 else own or dialogues), None)
        return (row.key, row) if row is not None else ("", None)


__all__ = ["CompanionAgent", "agent_row", "connected_agent", "row_sign", "state_words"]
