"""Between the windows and the conversations with agents."""

from __future__ import annotations

from concurrent.futures import Future
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
import logging
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal

from ai_agent.conversations.message_log import MessageRefused
from ai_agent.conversations.service import (
    ConversationService, MessageImage, check_message, conversation_service)
from ai_agent.external.activity import (
    ExternalAgentActivity, ExternalClientRecord, client_title, external_agent_activity)
from runtime.agent_hosts.general_stop import general_stop

if TYPE_CHECKING:
    from .screph_dialogues import ScrephDialogues

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MessageRecipient:
    """``conversation_id`` is empty for a connection and for a new dialogue: the first message begins it."""

    conversation_id: str
    session: str
    agent: str
    title: str  # of the dialogue; for a connection, since when it is there
    hint: str  # when the agent will read the message
    asleep: bool  # it will not read before the person continues its own chat
    written_at: str = ""  # when the person last wrote there; the rows stand in this order
    own: bool = False  # the agent of Screph itself: the dialogue lives in its window and has its session's id
    takes_pictures: bool = True  # by the settings of that agent
    # For the list of agents; a connected agent's alone, the Screph agent has ``LiveDialogue``.
    state: str = field(default="", compare=False)  # free, working, question, away
    stopped: bool = field(default=False, compare=False)  # by the person; it may be away as well
    detail: str = field(default="", compare=False)  # its question or the action it ordered last
    since: datetime | None = field(default=None, compare=False)  # that action, or its last sign of life
    waiting: int = field(default=0, compare=False)  # messages without an answer
    answered_at: str = field(default="", compare=False)
    chat_id: str = field(default="", compare=False)  # of its chat in Claude Code
    chat_name: str = field(default="", compare=False)  # then ``title`` is the same
    configure_model: Callable[[], None] | None = None


@dataclass(frozen=True, slots=True)
class SentMessage:
    recipient: MessageRecipient
    message_id: str
    number: int

    @property
    def phrase(self) -> str:
        return waking_phrase(self.recipient.conversation_id, self.number)


@dataclass(frozen=True, slots=True)
class Successor:
    """A client process the person can give a dialogue to."""

    session: str
    agent: str  # as it calls itself
    question: str


def waking_phrase(conversation_id: str, number: int) -> str:
    """For the agent's own chat. A new chat finds the message by it as well."""
    return QCoreApplication.translate(
        "AgentMessages", "Прочитай в Screph сообщение № {number} диалога {conversation} и выполни его",
    ).format(number=number, conversation=conversation_id)


class AgentMessages(QObject):
    """One per program. What concerns connected agents runs in the worker of the conversation service, and a
    window never waits for it. The dialogues of the Screph agent live in windows, so they stay in the GUI thread.

    A command returns its ticket, ``done`` or ``refused`` answers it. A window calls ``refresh``
    when it shows the rows and every few seconds while they are visible: a hint grows old without
    any event, and an agent calls Screph many times a second.
    """

    changed = Signal()  # ``rows`` has been read again
    connected_read = Signal()  # ``connected`` alone, after every reading
    written = Signal(str)  # the number of a conversation that has something new
    done = Signal(int, object)  # ticket and what the command gives
    refused = Signal(int, str)  # ticket and why nothing has changed, for the person
    _have = Signal(object)
    _answered = Signal(int, object, str)

    def __init__(self, service: ConversationService | None = None, activity: ExternalAgentActivity | None = None,
                 own: ScrephDialogues | None = None):
        super().__init__()
        self._service = service or conversation_service()
        self._activity = activity or external_agent_activity()
        self._own = own
        self.connected: tuple[MessageRecipient, ...] = ()
        self._reading = self._reads_own = False
        self._tickets = count(1)
        self.rows: tuple[MessageRecipient, ...] = ()
        self.ready = False  # ``rows`` has been read: no rows mean nobody to write to
        self._have.connect(self._accept)
        # Always later: a caller has to know the ticket before the answer to it comes.
        self._answered.connect(self._answer, Qt.ConnectionType.QueuedConnection)
        self._service.subscribe(self.written.emit)

    def refresh(self, *, own: bool = True) -> None:
        """``own=False`` leaves the dialogues of the Screph agent alone: their files are read in this thread."""
        self._reads_own = self._reads_own or own
        if not self._reading:
            self._reading = True
            self._service.post(self._read_rows)

    # -- commands

    def send(self, recipient: MessageRecipient, text: str, *, channel: str = "text",
             objects: Iterable[Mapping[str, Any]] = (), images: Iterable[Mapping[str, Any]] = (),
             answers: str = "") -> int:
        """Gives ``SentMessage``. An image has the fields of ``MessageImage``."""
        images = [MessageImage(**image) for image in images]
        if recipient.own:
            return self._send_own(recipient, text, channel=channel, objects=objects, images=images)
        return self._ticket(self._service.post(
            self._send, recipient, text, channel=channel, objects=objects, answers=answers, images=images))

    def read(self, conversation_id: str) -> int:
        """Gives ``ConversationService.state`` with ``recipient``, its row in the list, ``last_call`` of the
        agent, None when this program has not seen one, and ``successor`` when there is something to ask."""
        return self._ticket(self._service.post(self._read, conversation_id))

    def edit(self, conversation_id: str, message_id: str, text: str) -> int:
        return self._ticket(self._service.post(self._service.edit, conversation_id, message_id, text))

    def withdraw(self, conversation_id: str, message_id: str) -> int:
        return self._ticket(self._service.post_withdrawal(conversation_id, message_id))

    def begin(self, recipient: MessageRecipient) -> int:
        """Gives the number of the dialogue with this agent; a new one when it has none."""
        return self._ticket(self._service.post(
            lambda: recipient.conversation_id or self._first_message(recipient)))

    def stop(self, conversation_id: str) -> int:
        return self._ticket(self._service.post_stop(conversation_id))

    def resume(self, conversation_id: str) -> int:
        return self._ticket(self._service.post(self._service.resume, conversation_id))

    def dismiss_question(self, conversation_id: str, question_id: str) -> int:
        return self._ticket(self._service.post(self._service.dismiss_question, conversation_id, question_id))

    def hand_over(self, conversation_id: str, successor: Successor) -> int:
        return self._ticket(self._service.post(
            self._service.hand_over, conversation_id, session=successor.session, agent=successor.agent))

    def keep(self, conversation_id: str, successor: Successor) -> int:
        return self._ticket(self._service.post(self._service.keep, conversation_id, successor.session))

    def _ticket(self, future: Future) -> int:
        ticket = next(self._tickets)
        future.add_done_callback(lambda finished: self._finished(ticket, finished))
        return ticket

    # -- in the worker

    def _finished(self, ticket: int, future: Future) -> None:
        if future.cancelled():
            return  # the program is closing
        error = future.exception()
        self._answered.emit(ticket, None if error else future.result(), self._reason(error) if error else "")

    def _read_rows(self) -> None:
        rows = None
        try:
            rows = self._recipients()
        finally:
            self._have.emit(rows)

    def _recipients(self) -> tuple[MessageRecipient, ...]:
        seen = self._seen()
        conversations = self._service.conversations()
        rows = [self._recipient(row, seen) for row in conversations]
        taken = {row["client_session"] for row in conversations}
        rows += [self._recipient({
            "conversation_id": "", "client_session": record.session, "agent": record.name, "task_id": "",
            "title": self.tr("на связи с {time}").format(time=record.first_seen.strftime("%H:%M")),
            "waiting": self._service.waits(record.session), "written_at": "",
            "stopped": False, "question": "", "unanswered": 0, "answered_at": ""}, seen)
            for record in seen.values() if record.connected and record.session not in taken]
        return tuple(rows)

    def _seen(self) -> dict[str, ExternalClientRecord]:
        return {record.session: record for record in self._activity.sessions()}

    def _recipient(self, row: Mapping[str, Any], seen: Mapping[str, ExternalClientRecord]) -> MessageRecipient:
        agent, asleep, record = client_title(row["agent"]), False, seen.get(row["client_session"])
        if general_stop().active():
            hint = self.tr("ждёт кнопки «Разрешить продолжить»")
        elif row["waiting"]:
            hint = self.tr("прочтёт сразу")
        elif not row["client_session"]:  # a client without the wrapper does not tell whether it is there
            hint, asleep = self.tr("прочтёт, когда обратится к Screph"), True
        elif record is None or not record.connected:
            hint, asleep = (self.tr("не на связи, сообщение подождёт") if record is None else
                            self.tr("не на связи с {time}, сообщение подождёт").format(
                                time=record.last_seen.strftime("%H:%M"))), True
        elif record.chat_state == "waiting":
            hint, asleep = self.tr("ждёт вас в своём чате {agent}").format(agent=agent), True
        elif row["task_id"] or self._works(record):
            hint = self.tr("прочтёт при следующем обращении к Screph")
        elif record.chat_state == "busy":
            hint, asleep = self.tr("занят в своём чате; прочтёт, когда обратится к Screph"), True
        else:
            hint = self.tr("не работает; прочтёт, когда вы продолжите чат в {agent}").format(agent=agent)
            asleep = True
        chat_id, chat_name = (record.chat_id, record.chat_name) if record is not None else ("", "")
        return MessageRecipient(row["conversation_id"], row["client_session"], agent, chat_name or row["title"], hint,
                                asleep, written_at=row["written_at"], chat_id=chat_id, chat_name=chat_name,
                                **self._live(row, record))

    @staticmethod
    def _works(record: ExternalClientRecord) -> bool:
        """It has called lately and its chat, if that is known, has not ended its turn since."""
        return record.working and record.chat_state not in ("idle", "waiting")

    @classmethod
    def _live(cls, row: Mapping[str, Any], record: ExternalClientRecord | None) -> dict[str, Any]:
        if "question" not in row:  # the state of one dialogue: its window has no use for this
            return {}
        about = {"waiting": row["unanswered"], "answered_at": row["answered_at"], "stopped": row["stopped"]}
        there = record is not None and record.connected
        if row["question"]:
            return {**about, "state": "question", "detail": row["question"]}
        if row["waiting"]:  # the agent has called and stays on the line for a message
            return {**about, "state": "free"}
        if there and (row["task_id"] or cls._works(record)):
            return {**about, "state": "working", "detail": record.last_tool, "since": record.last_call}
        if not row["client_session"] and row["task_id"]:
            return {**about, "state": "working"}
        return {**about, "state": "free" if there else "away", "since": record.last_seen if record else None}

    def _read(self, conversation_id: str) -> dict[str, Any]:
        state, seen = self._service.state(conversation_id), self._seen()
        holder = seen.get(state["client_session"])
        return {**state, "recipient": self._recipient(state, seen), "successor": self._successor(state, seen),
                "last_call": holder.last_call if holder is not None else None}

    def _successor(self, state: Mapping[str, Any], seen: Mapping[str, ExternalClientRecord]) -> Successor | None:
        """Who asks for the dialogue, or a new process of the same agent when the former one is gone."""
        claims, agent = state["claims"], client_title(state["agent"])
        there = [record for record in seen.values() if record.connected and claims.get(record.session, "") is not None]
        for record in there:
            if record.session in claims:
                return Successor(record.session, record.name, self.tr(
                    "{agent}, на связи с {time}, просит этот диалог. Сейчас его ведёт другой чат. Отдать?").format(
                        agent=client_title(record.name), time=record.first_seen.strftime("%H:%M")))
        holder = seen.get(state["client_session"])
        if holder is None or not holder.connected:
            taken = {row["client_session"] for row in self._service.conversations()}
            for record in there:
                if record.session not in taken and client_title(record.name) == agent:
                    return Successor(record.session, record.name, self.tr(
                        "{agent} подключился заново в {time}. Отдать ему этот диалог?").format(
                            agent=agent, time=record.first_seen.strftime("%H:%M")))
        return None

    def _send(self, recipient: MessageRecipient, text: str, **content: Any) -> SentMessage:
        check_message(text, bool(content["objects"] or content["images"]))
        code = recipient.conversation_id or self._first_message(recipient)
        message_id = self._service.send(code, text, **content)
        return SentMessage(self._read(code)["recipient"], message_id, int(message_id.rpartition("-")[2]))

    def _first_message(self, recipient: MessageRecipient) -> str:
        """The agent may have begun a dialogue itself since the rows were read."""
        for row in self._service.conversations():
            if row["client_session"] == recipient.session:
                return row["conversation_id"]
        record = self._seen().get(recipient.session)
        return self._service.create(session=recipient.session, agent=record.name if record else "")

    def _reason(self, error: BaseException) -> str:
        code = error.code if isinstance(error, MessageRefused) else ""
        if code == "text_required":
            return self.tr("Напишите сообщение или добавьте объект.")
        if code == "text_too_long":
            return self.tr("Сообщение длиннее {limit} знаков. Сократите текст.").format(limit=error.details["limit"])
        if code == "conversation_unknown":
            return self.tr("Этого диалога больше нет. Выберите другого получателя.")
        if code == "dialogue_closed":
            return self.tr("Агент Screph не принял сообщение: его диалог закрыт или сам он выключен. "
                           "Выберите другого получателя.")
        if code == "codex_leads":
            return self.tr("Новые запросы сейчас получает Codex. Чтобы написать агенту Screph, нажмите "
                           "«Вернуться в Screph» в окне «Агенты».")
        if code in ("message_delivered", "message_received"):
            return self.tr("Агент уже получил это сообщение. Напишите исправление новым сообщением.")
        if code in ("message_answered", "message_withdrawn", "question_closed"):
            return self.tr("Уже закрыто: пока вы писали, пришёл ответ агента или сообщение отозвано.")
        logger.warning("agent.message.failed code=%s", code)  # the service has logged anything but a refusal
        return self.tr("Не удалось сохранить изменение. Повторите.")

    # -- in the GUI thread

    def last(self, window) -> MessageRecipient | None:
        """Whom the person wrote to last. ``window``: its dialogue counts also while it is closed."""
        closed = self._own.last(window) if self._own is not None and window is not None else None
        return max(filter(None, (*self.rows[:1], closed)), key=lambda row: row.written_at, default=None)

    def show_own(self, recipient: MessageRecipient) -> None:
        """Bring a dialogue of the Screph agent forward."""
        self._own.show(recipient)

    def _send_own(self, recipient: MessageRecipient, text: str, **content: Any) -> int:
        ticket, sent, refusal = next(self._tickets), None, ""
        try:
            sent = self._own.send(recipient, text, **content)
        except MessageRefused as error:
            refusal = self._reason(error)
        except Exception as error:  # a window that has not opened, a file that is not written
            logger.exception("agent.message.not_received")
            refusal = self._reason(error)
        self._answered.emit(ticket, sent, refusal)
        return ticket

    def _answer(self, ticket: int, result: object, refusal: str) -> None:
        if refusal:
            self.refused.emit(ticket, refusal)
        else:
            self.done.emit(ticket, result)

    def _accept(self, rows: tuple[MessageRecipient, ...] | None) -> None:
        self._reading = False
        if rows is not None:
            self.connected = rows
            self.connected_read.emit()
        if not self._reads_own:
            return
        self._reads_own = False
        own = self._own.rows() if self._own is not None else ()
        rows = tuple(sorted(self.connected + own, key=lambda row: row.written_at, reverse=True))
        if rows != self.rows or not self.ready:
            self.rows, self.ready = rows, True
            self.changed.emit()


_messages: AgentMessages | None = None


def agent_messages() -> AgentMessages:
    """The one of this program; the GUI thread makes it."""
    global _messages
    if _messages is None:
        from .screph_dialogues import ScrephDialogues

        _messages = AgentMessages(own=ScrephDialogues())
    return _messages
