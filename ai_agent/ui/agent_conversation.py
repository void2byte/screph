"""An explicitly opened conversation on Canvas. The recipient stays pinned until close."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.message_log import QUEUED
from .agent_messages import MessageRecipient, agent_messages
from .agent_roster import SCREPH, STOP, WAITS, _ask, dialogue_key
from .companion_agent import agent_row, connected_agent, state_words
from .message_captions import state_caption

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Answer:
    identity: str
    text: str
    at: str


def last_answer(rows) -> Answer | None:
    """Only public words. No system events, tool results, prompts, attachments or progress metadata."""
    for row in reversed(rows):
        identity, text = row.get("id"), row.get("content")
        if not identity or row.get("role") != "assistant" or not isinstance(text, str) or not text.strip():
            continue
        metadata = row.get("metadata") or {}
        if (metadata.get("chat_result_status") in ("cancelled", "awaiting_confirmation")
                or metadata.get("action_kind")):  # words of the program: a stop, an offer, a receipt
            continue
        try:
            at = datetime.fromisoformat(row.get("created_at", "")).astimezone().strftime("%H:%M")
        except (ValueError, TypeError, OverflowError, OSError):
            at = ""
        return Answer(identity, text.strip(), at)
    return None


class CompanionConversation(QObject):
    changed = Signal()
    notice = Signal(str)
    answered = Signal(str, str, bool, str)  # draft key, submitted text, success, explanation

    def __init__(self, places, roster):
        super().__init__(places)
        self.places, self.roster = places, roster
        self.messages = agent_messages()
        self.pending = {}
        self._refresh = QTimer(self, singleShot=True, interval=100, timeout=self._read)
        self.close()
        self.messages.done.connect(self._done)
        self.messages.refused.connect(self._refused)
        self.messages.written.connect(self._written)
        self.roster.changed.connect(self._check)
        conversation_coordinator().dialogues_changed.connect(self._native_changed)
        places.reset.connect(self._reset)

    def close(self):
        self._refresh.stop()
        self.key = self.session = self.draft_key = self.refusal = self.state = self.note = self._sent = ""
        self.name = self.tr("Скреп")
        self.row = self.recipient = self.last_answer = self._ticket = None
        self._again = False

    @Slot()
    def _reset(self):
        self.close()
        self.pending.clear()

    def open(self, key):
        """``key`` comes from ``CompanionAgent``; without one there is nobody to write to."""
        self.close()
        self.row = agent_row(self.roster, self.messages, key)
        if self.row is None:
            self.refusal = self.tr("Писать пока некому.")
            return
        self.key, self.name = key, self.row.name
        self.state = state_words(self.row, connected_agent(self.messages, key))
        self.recipient = self._find_recipient() if self.places.can_display(key) else None
        if self.recipient is None:
            self._unavailable()
            return
        self.session = self.recipient.conversation_id if self.recipient.own else self.recipient.store_session
        self.draft_key = f"{key}/{self.session}/{self.recipient.session}"
        self._read()

    def _find_recipient(self):
        if not self.row.key.startswith(SCREPH):
            return connected_agent(self.messages, self.key)
        if self.row.key != SCREPH:
            return self.messages.recipient(self.row.key, self.row.key.partition(":")[2])
        # A quiet dialogue has left the list, its window may be closed: the talk goes on there.
        session = self.key.partition(":")[2]
        there = self.messages.recipient(self.key, session)
        last = there or self.messages.last(self.places.workspace)
        if last is not None and last.own and last.conversation_id and session in ("", last.conversation_id):
            return last
        return MessageRecipient("", "", self.row.name, "", self.row.detail, False, own=True)

    @property
    def nobody(self):
        return self.row is None

    @property
    def waits(self):
        """For a decision or an answer of the person. Both are given in the dialogue."""
        return self.row is not None and self.row.group == WAITS

    @property
    def asks_last(self):
        """Its open question is the last answer as well: the bubble needs the text once."""
        return bool(self.last_answer and self.row) and self.row.detail == _ask("question", self.last_answer.text)

    @property
    def question(self):
        """The question which the next message answers. A window with a question of its own takes the answer itself."""
        asked = self.asks_last and self.recipient and not self.recipient.own and self.recipient.state == "question"
        return self.last_answer.identity if asked else ""

    @property
    def can_stop(self):
        return self.row is not None and self.row.command == STOP

    def stop(self):
        """The command of the row in the list «Агенты»."""
        row = agent_row(self.roster, self.messages, self.key)
        if row is None or row.command != STOP:  # it has finished meanwhile
            return
        try:
            row.act()
        except (LookupError, OSError, RuntimeError, ValueError):
            logger.exception("companion.stop_failed")
            self.notice.emit(self.tr("Не остановлено: работа агента уже изменилась."))
        self.roster.schedule()

    def answer_seen(self):
        """The person has the last answer in full before them."""
        if self.last_answer is not None and self.row is not None and self.row.new_answer:
            self.roster.saw_answer(self.row.key)

    def _unavailable(self):
        self._refresh.stop()
        self.recipient = self.last_answer = self._ticket = None
        self.refusal = self.tr("Здесь сейчас написать нельзя. Откройте чат.")
        self.changed.emit()

    @Slot()
    def _check(self):
        if self.recipient is None:
            return
        row, live = agent_row(self.roster, self.messages, self.key), connected_agent(self.messages, self.key)
        if row is None or not self.places.can_display(self.key):
            self._unavailable()
            return
        if not self.recipient.own:
            if (live is None or live.session != self.recipient.session
                    or self.session and live.store_session != self.session):
                self._unavailable()
                return
            self.recipient = live
            if live.store_session and not self.session:  # the agent has begun the dialogue itself
                self._continue(live)
        state = state_words(row, live)
        changed, self.row, self.state = (row, state) != (self.row, self.state), row, state
        if changed:
            self.changed.emit()

    def _continue(self, recipient):
        """After the first message the dialogue exists. The draft in the bubble keeps its key."""
        self.recipient = recipient
        self.session = recipient.conversation_id if recipient.own else recipient.store_session
        if recipient.own:
            self.key = dialogue_key(self.session)
        self._refresh.start()

    @Slot()
    def _native_changed(self):
        if self.recipient and self.recipient.own and not self._refresh.isActive():
            self._refresh.start()

    @Slot(str)
    def _written(self, code):
        if self.recipient and not self.recipient.own and code == self.recipient.conversation_id:
            if not self._refresh.isActive():
                self._refresh.start()

    def _read(self):
        if self.recipient is None or not self.session:
            return
        if self.recipient.own:
            rows = self.messages.own_transcript(self.session)
            if rows is not None:  # its window may be closed: a message opens it again
                self._accept(rows)
        elif self._ticket is not None:
            self._again = True
        else:
            self._ticket = self.messages.read(self.recipient.conversation_id)

    def _accept(self, rows, messages=None):
        answer, note = last_answer(rows), self.note
        if answer != self.last_answer:
            note = self._sent = ""  # it was about the message before this answer
        elif (about := (messages or {}).get(self._sent)) and about["state"] != QUEUED:
            note = self.tr("Ваше сообщение: {state}").format(
                state=state_caption(about["state"], sent_at="", taken_at=about["taken_at"]))
        if (answer, note) != (self.last_answer, self.note):
            self.last_answer, self.note = answer, note
            self.changed.emit()

    def send(self, text):
        self._check()
        if not self.recipient or not text.strip() or self.draft_key in {key for key, _ in self.pending.values()}:
            return False, self.refusal or self.tr("Сначала дождитесь сохранения предыдущего сообщения.")
        if self.recipient.own and self.session and self.messages.recipient(
                dialogue_key(self.session), self.session) is None:
            self.messages.show_own(self.recipient)
        ticket = self.messages.send(self.recipient, text, answers=self.question, expected_session=self.session)
        self.pending[ticket] = self.draft_key, text
        return True, ""

    def show(self):
        if self.session and self.row is not None and ":" in self.row.key and self.places.present(self.row.key):
            return self.places.show_dialogue(self.row.key, self.session)
        window = self.places.open_agents()
        if self.row is not None:
            self.row.open(window)
        return True, ""

    def connect_agent(self):
        """The menu of «Новый чат» under the list of dialogues."""
        window = self.places.open_agents()
        button = window.views.history_panel.list.new_button
        window.open_responders(button if button.isVisible() else window, begin=True)

    @Slot(int, object)
    def _done(self, ticket, result):
        if ticket == self._ticket:
            self._ticket = None
            if result["session_id"] != self.session or result["client_session"] != self.recipient.session:
                self._unavailable()
                return
            self._accept(result["rows"], result["messages"])
            if self._again:
                self._again = False
                self._refresh.start()
        elif pending := self.pending.pop(ticket, None):
            if self.recipient and self.draft_key == pending[0]:
                self._sent, self.note = result.message_id, self.tr("Отправлено")
                self._continue(result.recipient)
                self.changed.emit()
            self.answered.emit(*pending, True, self.tr("Отправлено · {hint}").format(hint=result.recipient.hint))

    @Slot(int, str)
    def _refused(self, ticket, reason):
        if ticket == self._ticket:
            self._ticket = None
            self._check()
            if self.recipient:
                # Reading the last answer and sending a message have independent outcomes.
                self.notice.emit(reason)
                if self._again:
                    self._again = False
                    self._refresh.start()
        elif pending := self.pending.pop(ticket, None):
            self.answered.emit(*pending, False, reason)
