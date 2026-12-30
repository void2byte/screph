"""Whom the character stands for: one agent, by the list «Агенты», and only the person changes a choice."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Signal

from ai_agent.conversations.coordination import LiveDialogue
from ai_agent.ui.agent_messages import MessageRecipient, SentMessage
from ai_agent.ui.agent_roster import AWAY, FREE, SCREPH, SETTINGS, WORKS, AgentFacts, AgentRow, agent_rows
from ai_agent.ui.companion_agent import CompanionAgent


class _Messages(QObject):
    done = Signal(int, object)
    refused = Signal(int, str)
    connected = ()

    def last(self, _workspace):
        return None


class _Roster(QObject):
    changed = Signal()
    rows = ()


class _View(QObject):
    anchors_changed = Signal()
    agent_chosen = Signal(str)
    shown = ""

    def shown_key(self):
        return self.shown


def _agent(code, name, **about):
    return MessageRecipient(code, f"client-{name}", name, name, "прочтёт сразу", False, **about)


@pytest.fixture
def stage(qtbot):
    chat = SimpleNamespace(roster=_Roster(), messages=_Messages())
    view = _View()
    agent = CompanionAgent(SimpleNamespace(companion_conversation=lambda: chat, workspace=None), view)

    def show(*rows, connected=()):
        chat.messages.connected = tuple(connected)
        chat.roster.rows = rows
        chat.roster.changed.emit()
        return agent.key

    yield SimpleNamespace(agent=agent, view=view, messages=chat.messages, show=show)
    view.deleteLater()


IDLE = AgentRow(SCREPH, FREE, "Агент Screph", "Агент Screph", "свободен")
CLAUDE = AgentRow("agent:c", WORKS, "Claude Code", "Claude Code", "читает кадр")
CODEX = AgentRow("agent:x", FREE, "Codex", "Codex", "прочтёт сразу")


def test_without_a_choice_it_follows_the_work_and_the_last_talk(stage):
    assert stage.agent.key == "" and stage.agent.sign == "" and stage.agent.words == ""
    assert stage.show(AgentRow(SCREPH, AWAY, "Агент Screph", "", "выключен", command=SETTINGS)) == ""
    assert stage.show(IDLE) == SCREPH
    assert stage.show(IDLE, CLAUDE) == "agent:c"  # the only dialogue
    assert stage.show(IDLE, CLAUDE, CODEX) == SCREPH
    written = [_agent("c", "Claude Code"), _agent("x", "Codex", written_at="2026-12-30T10:00:00")]
    assert stage.show(IDLE, CLAUDE, CODEX, connected=written) == "agent:x"
    stage.view.shown = "agent:c"
    stage.view.anchors_changed.emit()
    assert stage.agent.key == "agent:c"


def test_only_the_person_changes_a_choice(stage):
    both = (_agent("c", "Claude Code"), _agent("x", "Codex"))
    stage.show(IDLE, CLAUDE, CODEX, connected=both)
    stage.view.agent_chosen.emit("agent:x")
    stage.view.shown = "agent:c"
    stage.view.anchors_changed.emit()
    assert stage.agent.key == "agent:x"
    # It has gone and left the list. The message will wait for it.
    assert stage.show(IDLE, CLAUDE, connected=both) == "agent:x"
    assert stage.agent.sign == "away" and "прочтёт сразу" in stage.agent.words
    stage.messages.done.emit(1, SentMessage(both[0], "msg-1", 1))  # from any window
    assert stage.agent.key == "agent:c"
    stage.view.shown = "agent:x"
    stage.view.agent_chosen.emit("")  # «the agent that worked last»
    assert stage.agent.key == "agent:x"
    stage.messages.done.emit(2, SentMessage(_agent("s1", "Агент Screph", own=True), "msg-1", 1))
    assert stage.agent.key == "screph:s1" and stage.agent.row is IDLE  # a quiet dialogue has left the list


def test_the_sign_comes_from_the_list(stage):
    commands = Mock()

    def sign(connected=(), dialogues=(), **about):
        rows = agent_rows(AgentFacts(connected=connected, dialogues=dialogues, **about), commands)
        stage.view.shown = next(row.key for row in rows if ":" in row.key)
        stage.show(*rows, connected=connected)
        return stage.agent.sign

    assert sign([_agent("c", "Claude Code", state="working")]) == "works"
    assert sign([_agent("c", "Claude Code", state="question", detail="Подвинуть?")]) == "asks"
    assert "Подвинуть?" in stage.agent.words
    assert sign([_agent("c", "Claude Code", state="free", answered_at="2")], since="1") == "answered"
    assert sign([_agent("c", "Claude Code", state="free", stopped=True)]) == "stopped"
    assert sign([_agent("c", "Claude Code", state="free")], all_stopped=True) == "stopped"
    assert sign([_agent("c", "Claude Code", state="away", waiting=1)]) == "away"
    assert sign([_agent("c", "Claude Code", state="free")]) == ""
    broken = LiveDialogue("s", object(), "Меню", Mock(), state="failed")
    assert sign(dialogues=[broken]) == "failed"
