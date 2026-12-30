"""Who the agents are and what they do now: the content of the list and of the button «Агенты».

Nothing here is a second record of the agents. The rows are made anew from their owners: the windows of
the Screph agent (``ConversationCoordinator.dialogues``), the conversations of connected agents
(``AgentMessages.connected``) and the windows of Screph Code (``agents_port``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from functools import partial
import logging

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from ai_agent.backends.contracts import API_KEY, CHATGPT_ACCOUNT, CODEX, OPENCODEX, OWN_APPLICATION
from ai_agent.conversations.controller import default_payment
from ai_agent.conversations.coordination import LiveDialogue, conversation_coordinator
from ai_agent.conversations.service import conversation_service
from ai_agent.external.activity import external_agent_activity
from ai_agent.settings_access import AIAgentSettingsAccess
from runtime.agent_hosts.general_stop import general_stop
from ui_common import notifications
from ui_common.agents_button import AgentsButton, AgentsSummary, CodeAgent, agents_port
from ui_common.agents_stop import agents_stop_port

from .action_card import action_title
from .agent_messages import AgentMessages, MessageRecipient, agent_messages
from .message_captions import age, clock, short_name
from .screph_dialogues import (
    agents_places, default_model_issue, open_agent_settings, open_agents_window, open_model_connections)

logger = logging.getLogger(__name__)
translate = QCoreApplication.translate

WAITS, WORKS, FREE, AWAY = GROUPS = ("waits", "works", "free", "away")
STOP, RESUME, SETTINGS = "stop", "resume", "settings"  # the command of a row
STOPPED, FAILED = "stopped", "failed"  # the state of a row
SCREPH = "screph"  # the row of the Screph agent when it has no dialogue of its own in the list

REFRESH_MS = 350
LOOK_AGAIN_MS = 3000  # "2 min ago" and "away since" change without any event


def dialogue_key(session_id: str, conversation_id: str = "") -> str:
    """One identity for a dialogue in the list and on the timeline."""
    return f"agent:{conversation_id}" if conversation_id else f"screph:{session_id}"


@dataclass(frozen=True)
class AgentRow:
    key: str
    group: str
    name: str                   # of its chat in Claude Code or Codex, otherwise of the program
    title: str                  # the first line: who, and the dialogue
    detail: str                 # the second line: what is happening
    place: str = ""             # where the agent works and who pays; the first line may not have it
    command: str = ""
    new_answer: bool = False    # the person has not seen the answer yet
    state: str = ""             # what the group does not tell: the person has stopped it, or its work broke off
    parent: str = ""            # the key of the agent that ordered this work
    subject: str = ""           # the name of the dialogue alone; without one the row is known by the agent
    program: str = ""           # when ``name`` is the one of the chat
    open: Callable = field(default=lambda window: None, compare=False)
    act: Callable = field(default=lambda: None, compare=False)

    @property
    def hint(self) -> str:
        """Everything about the agent in words; a screen reader says the same."""
        return "\n".join(filter(None, (self.title, self.detail, self.place if self.place not in self.title else "")))


@dataclass(frozen=True)
class AgentFacts:
    """What the owners say at this moment."""

    dialogues: Sequence[LiveDialogue] = ()
    connected: Sequence[MessageRecipient] = ()
    code: Mapping[str, CodeAgent] = field(default_factory=dict)
    all_stopped: bool = False
    screph_enabled: bool = True
    screph_payment: str = API_KEY  # of its next dialogue
    access: bool = True            # connected agents are let into Screph
    on_screen: frozenset[str] = frozenset()     # sessions and numbers of dialogues
    seen: Mapping[str, str] = field(default_factory=dict)  # when a dialogue was on screen last
    since: str = ""                # answers before it are not new
    model_issue: str = ""          # of the next dialogue


def agent_rows(facts: AgentFacts, commands: "AgentCommands") -> tuple[AgentRow, ...]:
    """The rows by group; the subagents stand after the agent that ordered their work."""
    # The window with the task of a connected agent adds to the row of that agent.
    tasks = {item.conversation_id: item for item in facts.dialogues if item.conversation_id}
    known = {agent.conversation_id for agent in facts.connected}
    connected = [agent for agent in facts.connected if agent.state != "away" or agent.waiting]
    connected += [MessageRecipient(code, "", translate("AgentRoster", "Подключённый агент"), task.title, "", False)
                  for code, task in tasks.items() if task.live and code not in known]
    keys, rows = {}, []
    for agent in connected if facts.access else ():
        task = tasks.get(agent.conversation_id)
        rows.append(_connected_row(facts, agent, task, commands))
        if task is not None:
            keys[id(task.window)] = rows[-1].key
    if not facts.access:
        rows.append(_closed_row())
    parents = {id(item.parent) for item in facts.dialogues if item.parent is not None}
    own = [item for item in facts.dialogues if not item.conversation_id and _in_list(facts, item, parents)]
    keys.update({id(item.window): dialogue_key(item.key) for item in own})
    own = [_screph_row(facts, item, keys, commands) for item in own] or [_idle_row(facts, commands)]
    return _nested([*own, *rows, *(_code_row(facts, key, agent) for key, agent in facts.code.items())])


def _in_list(facts: AgentFacts, dialogue: LiveDialogue, parents: set[int]) -> bool:
    """A window with nothing to say stays out of the list unless the person sees it."""
    if dialogue.live or id(dialogue.window) in parents:
        return True
    return facts.screph_enabled and (
        dialogue.key in facts.on_screen or dialogue.state == "failed" or bool(dialogue.waiting)
        or _is_new(facts, dialogue.key, max(dialogue.answered_at, dialogue.failed_at)))


def review_summary(count: int) -> AgentsSummary:
    """While the agents themselves have nothing to say: nobody has looked at what they have made or changed."""
    return AgentsSummary(translate("AgentsButton", "Проверить: {count}").format(count=count),
                         translate("AgentsButton", "Показать по очереди, что агент сделал и изменил на Canvas"))


def agents_summary(rows: Sequence[AgentRow], *, all_stopped: bool) -> AgentsSummary:
    waits = [row for row in rows if row.group == WAITS and not row.parent]
    works = [row for row in rows if row.group == WORKS and not row.parent]
    if waits:
        caption = translate("AgentsButton", "Ждут вас: {count}").format(count=len(waits))
    elif all_stopped:
        caption = translate("AgentsButton", "Агенты остановлены")
    elif len(works) == 1:
        caption = translate("AgentsButton", "{agent} работает").format(agent=short_name(works[0].name, 14))
    elif works:
        caption = translate("AgentsButton", "Работают: {count}").format(count=len(works))
    else:
        caption = translate("AgentsButton", "Агенты")
    lines = [f"{row.title}: {row.detail}" for row in (*waits, *works)][:8]
    return AgentsSummary(caption, "\n".join(lines) or translate("AgentsButton", "Открыть окно «Агенты»"), bool(waits))


def _region_reviews() -> list:
    """Of the Selectors on the screen."""
    reviews = (getattr(window, "agent_region_review", None) for kind, window in agents_places() if kind == "selector")
    return [review for review in reviews if review is not None and review.fresh]


def open_region_review(requester=None):
    """For the button while its caption speaks of the review."""
    reviews = _region_reviews()
    if not reviews:
        return open_agents_window(requester)
    review = next((item for item in reviews if item.parent() is requester), reviews[0])
    review.start()
    return review.parent()


def _connected_row(facts: AgentFacts, agent: MessageRecipient, window: LiveDialogue | None,
                   commands: "AgentCommands") -> AgentRow:
    place = _place(OWN_APPLICATION)
    # Codex works both ways; where the name alone may mislead, the place stands beside it.
    own_name = agent.chat_name or (agent.title if agent.conversation_id else "")
    named = agent.agent == CODEX.title or not own_name
    row = AgentRow(
        key=dialogue_key(agent.session, agent.conversation_id or agent.session), group=FREE, name=agent.name,
        title=" · ".join(filter(None, (agent.name, agent.agent if agent.chat_name else "", place if named else "",
                                       "" if agent.chat_name else own_name))),
        subject=own_name, program=agent.agent if agent.chat_name else "",
        detail=agent.hint, place=place, new_answer=_is_new(facts, agent.conversation_id, agent.answered_at),
        open=partial(commands.open_connected, agent))
    if window is not None and window.state in ("decision", "question"):
        return replace(row, group=WAITS, detail=_ask(window.state, window.detail))
    if agent.state == "question":
        return replace(row, group=WAITS, detail=_ask("question", agent.detail))
    stopped = facts.all_stopped or agent.stopped
    if stopped:
        row = replace(row, detail=_stopped(agent.waiting), command="" if facts.all_stopped else RESUME,
                      act=partial(commands.resume_connected, agent), state=STOPPED)
    elif agent.state == "working" or window is not None and window.state == "working":
        return replace(row, group=WORKS, detail=_work(action_title(agent.detail), agent.since),
                       command=STOP if agent.conversation_id else "", act=partial(commands.stop_connected, agent))
    if agent.state == "away":
        waiting = row.detail if stopped else translate(
            "AgentRoster", "сообщений ждёт: {count}").format(count=agent.waiting)
        return replace(row, group=AWAY, detail=waiting if agent.since is None else translate(
            "AgentRoster", "с {time}, {waiting}").format(time=clock(agent.since), waiting=waiting))
    return row


def _screph_row(facts: AgentFacts, dialogue: LiveDialogue, keys: Mapping[int, str],
                commands: "AgentCommands") -> AgentRow:
    parent = keys.get(id(dialogue.parent), "") if dialogue.parent is not None else ""
    name, place = _screph_name(), _place(dialogue.payment)
    row = AgentRow(
        key=dialogue_key(dialogue.key), group=FREE, name=name, detail=dialogue.hint, place=place, parent=parent,
        title=(dialogue.title or translate("AgentRoster", "Субагент")) if parent else
        " · ".join(filter(None, (name, place, dialogue.title))), subject=dialogue.title,
        new_answer=not parent and _is_new(facts, dialogue.key, dialogue.answered_at),
        open=partial(commands.open_dialogue, dialogue))
    if dialogue.state in ("decision", "question"):
        return replace(row, group=WAITS, detail=_ask(dialogue.state, dialogue.detail))
    if dialogue.state == "working":
        return replace(row, group=WORKS, detail=_work(dialogue.detail, dialogue.acted_at),
                       command=STOP if dialogue.stop else "", act=dialogue.stop or row.act)
    if facts.all_stopped or dialogue.state == "stopped":
        return replace(row, detail=_stopped(dialogue.waiting), act=dialogue.resume or row.act, state=STOPPED,
                       command=RESUME if dialogue.resume and not facts.all_stopped else "")
    if dialogue.needs_model:
        return replace(row, group=AWAY, command=SETTINGS, act=open_model_connections)
    if dialogue.state == "failed" or not parent and _is_new(facts, dialogue.key, dialogue.failed_at):
        return replace(row, group=WAITS, detail=translate("AgentRoster", "работа прервалась, ответа нет"),
                       new_answer=False, command=RESUME if dialogue.resume else "", act=dialogue.resume or row.act,
                       state=FAILED)
    return row


def _idle_row(facts: AgentFacts, commands: "AgentCommands") -> AgentRow:
    name, place = _screph_name(), _place(facts.screph_payment)
    if not facts.screph_enabled:
        return AgentRow(SCREPH, AWAY, name, name, translate("AgentRoster", "выключен"), place, SETTINGS,
                        open=lambda window: open_agent_settings(), act=open_agent_settings)
    if facts.model_issue and not facts.all_stopped:
        return AgentRow(SCREPH, AWAY, name, f"{name} · {place}", facts.model_issue, place, SETTINGS,
                        open=commands.open_screph, act=open_model_connections)
    return AgentRow(SCREPH, FREE, name, f"{name} · {place}",
                    _stopped(0) if facts.all_stopped else translate("AgentRoster", "свободен"), place,
                    open=commands.open_screph, state=STOPPED if facts.all_stopped else "")


def _closed_row() -> AgentRow:
    name = translate("AgentRoster", "Подключённые агенты")
    return AgentRow("access", AWAY, name, name, translate("AgentRoster", "доступ закрыт"), command=SETTINGS,
                    open=lambda window: open_agent_settings(), act=open_agent_settings)


def _code_row(facts: AgentFacts, key: str, agent: CodeAgent) -> AgentRow:
    group = {"question": WAITS, "working": WORKS}.get(agent.state, FREE)
    detail = {WAITS: _ask("question", agent.detail), WORKS: _work(agent.detail, None),
              FREE: _stopped(0) if facts.all_stopped else translate("AgentRoster", "свободен")}[group]
    return AgentRow(f"code:{key}", group, "Screph Code", "Screph Code", detail,
                    translate("AgentRoster", "чат в окне Screph Code"),
                    open=lambda window: agent.show and agent.show())


def _nested(rows: Sequence[AgentRow]) -> tuple[AgentRow, ...]:
    children: dict[str, list[AgentRow]] = {}
    for row in rows:
        children.setdefault(row.parent, []).append(row)

    def family(row: AgentRow) -> list[AgentRow]:  # a subagent may order work as well
        return [row, *(item for child in children.get(row.key, ()) for item in family(child))]

    families = []
    for row in children.get("", ()):
        first, *others = family(row)
        # A subagent that waits for the person must not hide in the group of its idle parent.
        group = min((first.group, *(item.group for item in others)), key=GROUPS.index)
        families.append((replace(first, group=group), *others))
    families.sort(key=lambda rows: GROUPS.index(rows[0].group))
    return tuple(item for rows in families for item in rows)


def _is_new(facts: AgentFacts, dialogue: str, answered_at: str) -> bool:
    return bool(answered_at and dialogue not in facts.on_screen
                and answered_at > max(facts.since, facts.seen.get(dialogue, "")))


def _screph_name() -> str:
    return translate("AgentMessages", "Агент Screph")


def _place(payment: str) -> str:
    return {API_KEY: translate("AgentRoster", "ключ API"), CHATGPT_ACCOUNT: translate("AgentRoster", "аккаунт ChatGPT"),
            OPENCODEX: "OpenCodex", OWN_APPLICATION: translate("AgentRoster", "своё приложение")}[payment]


def _ask(state: str, detail: str) -> str:
    if state == "question":
        return translate("AgentRoster", "спрашивает: {question}").format(question=_line(detail))
    return (translate("AgentRoster", "ждёт разрешения: {action}").format(action=_line(detail)) if detail
            else translate("AgentRoster", "ждёт вашего решения"))


def _work(action: str, since: datetime | None) -> str:
    return ", ".join(filter(None, (_line(action) or translate("AgentRoster", "работает"), age(since) if since else "")))


def _stopped(waiting: int) -> str:
    return (translate("AgentRoster", "остановлен, сообщений ждёт: {count}").format(count=waiting) if waiting
            else translate("AgentRoster", "остановлен"))


def _line(text: str) -> str:
    return " ".join(str(text).split())[:200]


class AgentCommands:
    """What a row does. ``window`` is the window «Агенты» where the person chose it."""

    def __init__(self, messages: AgentMessages) -> None:
        self._messages = messages
        self._asked: dict[int, tuple | None] = {}  # by ticket: the window that opens the dialogue and what follows
        messages.done.connect(self._done)
        messages.refused.connect(self._refused)

    def open_dialogue(self, dialogue: LiveDialogue, window) -> None:
        if dialogue.window is window:
            window.conversations.show_own()
        else:  # one window leads a dialogue
            dialogue.show()

    def open_screph(self, window) -> None:
        window.conversations.show_screph()

    def open_connected(self, agent: MessageRecipient, window,
                       then: Callable[[str], None] = lambda _number: None) -> None:
        if agent.conversation_id:
            self._open(agent.conversation_id, window, then)
        else:
            self._asked[self._messages.begin(agent)] = window, then

    @staticmethod
    def _open(conversation_id: str, window, then: Callable[[str], None]) -> None:
        window.conversations.open(conversation_service().session_id(conversation_id))
        then(conversation_id)

    def stop_connected(self, agent: MessageRecipient) -> None:
        self._asked[self._messages.stop(agent.conversation_id)] = None

    def resume_connected(self, agent: MessageRecipient) -> None:
        self._asked[self._messages.resume(agent.conversation_id)] = None

    def _done(self, ticket: int, conversation_id: object) -> None:
        asked = self._asked.pop(ticket, None)
        if asked is not None and isValid(asked[0]):
            self._open(conversation_id, *asked)

    def _refused(self, ticket: int, reason: str) -> None:
        if ticket in self._asked:  # the others have their own window to say it
            del self._asked[ticket]
            notifications.warning(QApplication.activeWindow(), translate("AgentList", "Агенты"), reason)


class AgentRoster(QObject):
    """One per program, in the GUI thread. Nothing here reads the disk."""

    changed = Signal()  # ``rows``
    review_changed = Signal()  # of the frames which agents have made in some Selector
    display_mode_changed = Signal()  # The menu can change this without opening Settings.

    def __init__(self, messages: AgentMessages | None = None) -> None:
        super().__init__(QCoreApplication.instance())
        self.rows: tuple[AgentRow, ...] = ()
        self._messages = messages or agent_messages()
        self._commands = AgentCommands(self._messages)
        self._seen: dict[str, str] = {}
        self._places: dict[str, int] = {}  # of connected agents, as they came: their owner sorts by the last record
        self._since = datetime.now(timezone.utc).isoformat()
        self._stale = True  # the conversations of connected agents may have changed
        self._lists: list = []
        self._model_issue: str | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._refresh)
        self._look = QTimer(self)
        self._look.setInterval(LOOK_AGAIN_MS)
        self._look.timeout.connect(self._look_again)
        activity = external_agent_activity()
        for signal in (conversation_coordinator().dialogues_changed, activity.changed, activity.access_changed,
                       self._messages.written, agents_stop_port().changed):
            signal.connect(self.schedule)
        self._messages.connected_read.connect(self._start)
        self.review_changed.connect(self._start)
        agents_port().code_changed.connect(self._start)
        self.schedule()

    @Slot()
    def schedule(self) -> None:
        self._stale = True
        self._start()

    @Slot()
    def _start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def watch(self, shown_list) -> None:
        """While this list is on screen, the times in the rows go on."""
        self._lists.append(shown_list)
        self._model_issue = None
        self._look.start()
        self.schedule()

    def open_connected(self, agent: MessageRecipient, window, then: Callable[[str], None]) -> None:
        """Show its dialogue in this window «Агенты»; an agent without one gets it.

        ``then`` gets the number of the dialogue afterwards, also when the window has refused to show it.
        """
        self._commands.open_connected(agent, window, then)

    def connected_agents(self) -> tuple[MessageRecipient, ...]:
        """The agents on the line."""
        return tuple(agent for agent in self._messages.connected if agent.state != "away")

    def known_chats(self) -> dict[str, MessageRecipient]:
        """Every own chat which has had a dialogue in this project, on the line or not, by that chat."""
        known: dict[str, MessageRecipient] = {}
        for agent in self._messages.connected:
            if agent.chat_id and (agent.chat_id not in known or agent.state != "away"):
                known[agent.chat_id] = agent
        return known

    def saw_answer(self, key: str) -> None:
        """The person has read the answer of this row beside the character, without its dialogue."""
        self._seen[key.partition(":")[2]] = datetime.now(timezone.utc).isoformat()
        self.schedule()

    def _look_again(self) -> None:
        self._model_issue = None
        self._lists = [item for item in self._lists if isValid(item) and item.isVisible()]
        if self._lists:
            self.schedule()
        else:
            self._look.stop()

    def _refresh(self) -> None:
        if self._stale:
            self._stale = False
            self._messages.refresh(own=False)
        facts = self._facts()
        rows = agent_rows(facts, self._commands)
        changed, self.rows = rows != self.rows, rows
        summary = agents_summary(rows, all_stopped=facts.all_stopped)
        quiet = not facts.all_stopped and all(row.parent or row.group not in (WAITS, WORKS) for row in rows)
        if quiet and (count := sum(len(review.fresh) for review in _region_reviews())):
            agents_port().publish(review_summary(count), open_region_review)
        else:
            agents_port().publish(summary, open_agents_window)
        if changed:
            self.changed.emit()

    def _facts(self) -> AgentFacts:
        coordinator = conversation_coordinator()
        on_screen, now = frozenset(coordinator.on_screen()), datetime.now(timezone.utc).isoformat()
        self._seen.update(dict.fromkeys(on_screen, now))
        connected = {agent.conversation_id or agent.session: agent for agent in self._messages.connected}
        for key in connected:
            self._places.setdefault(key, len(self._places))
        facts = AgentFacts(coordinator.dialogues(), [connected[key] for key in sorted(connected, key=self._places.get)],
                           dict(agents_port().code), general_stop().active(), on_screen=on_screen, seen=self._seen,
                           since=self._since)
        if place := next(iter(agents_places()), None):
            settings = place[1].settings_manager
            access = AIAgentSettingsAccess(settings)
            enabled = access.load().enabled
            if self._lists and enabled and self._model_issue is None:
                self._model_issue = default_model_issue(settings)
            facts = replace(facts, screph_enabled=enabled, access=access.connected_agents_enabled(),
                            model_issue=self._model_issue or "",
                            screph_payment=default_payment(settings))
        return facts


_roster: AgentRoster | None = None


def agent_roster() -> AgentRoster:
    global _roster
    if _roster is None or not isValid(_roster):
        _roster = AgentRoster()
    return _roster


def install_agents_button(parent) -> AgentsButton:
    agent_roster()  # it keeps the summary on the button up to date
    return AgentsButton(parent)


__all__ = ["AgentFacts", "AgentRow", "AgentRoster", "agent_roster", "agent_rows", "agents_summary",
           "install_agents_button"]
