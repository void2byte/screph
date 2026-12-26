"""One dialogue with a connected agent: its messages with their states and the field for the next one."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import Any, Callable, Mapping, Sequence

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ai_agent.chat.transcript import transcript_messages
from ai_agent.conversations.message_log import DECLINED, DELIVERED, QUESTION, QUEUED, RECEIVED, WORKING
from runtime.agent_hosts.general_stop import general_stop
from ui_common.agent_chat.composer import ChatComposer, ChatComposerFrame, ChatSubmitButton
from ui_common.agent_chat.controls import ChatIconButton
from ui_common.agent_chat.footer import ChatFooter
from ui_common.agent_chat.rendering import TranscriptMessage
from ui_common.agent_chat.transcript_view import ChatTranscriptView
from ui_common.voice_input import MessageDictation

from .agent_messages import AgentMessages, MessageRecipient, Successor, agent_messages, waking_phrase
from .message_captions import clock, state_caption
from .message_links import attached_links, object_name, open_link

READ_INTERVAL_MS = 5000  # ages and the hint grow old without any event


class ConnectedAgentChat(QWidget):
    """What is typed here becomes a message in the dialogue and starts no model."""

    field_changed = Signal()  # to whom the text goes, or whether it is an earlier message now
    changed = Signal()  # something new in the dialogue, also while another page covers this one

    def __init__(self, parent: QWidget | None = None, *, messages: AgentMessages | None = None,
                 recorder: Any = None, attachments: Any = None) -> None:
        """``attachments``: what goes with the next message, see ``AgentWorkspaceWindow.follow_field``."""
        super().__init__(parent)
        self._messages = messages or agent_messages()
        self._attachments = attachments
        self._id = ""
        self._state: Mapping[str, Any] = {}
        self._rows: dict[str, Mapping[str, Any]] = {}
        self._reading = 0
        self._stale = False
        self._sending = 0
        self._sent_from = ""
        self._commands: set[int] = set()
        self._drafts: dict[str, str] = {}
        self._edited = ""
        self._answered = ""
        self._kept = ""  # the draft that waits while an earlier message is edited

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.transcript = ChatTranscriptView(self)
        layout.addWidget(self.transcript, 1)
        self.stopped_row, self.stopped_label, self.resume_button = self._row("connectedAgentResume")
        layout.addWidget(self.stopped_row)
        self.successor_row, self.successor_label, self.hand_over_button = self._row("connectedAgentHandOver")
        self.keep_button = QPushButton(self.successor_row)
        self.keep_button.setObjectName("connectedAgentKeep")
        self.successor_row.layout().addWidget(self.keep_button)
        layout.addWidget(self.successor_row)
        self.frame = ChatComposerFrame(self)
        layout.addWidget(self.frame)
        self.recipient_label, self.hint_label, self.notice_label = QLabel(self), QLabel(self), QLabel(self)
        for label in (self.recipient_label, self.hint_label, self.notice_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        self.recipient_label.setStyleSheet("font-weight:600;")
        self.hint_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self.mode_row, self.mode_label, self.mode_cancel_button = self._row("connectedAgentCancelMode")
        self.field = ChatComposer(self.frame)
        self.field.setObjectName("connectedAgentField")
        self.transcript.bind_search_shortcut(self.field)
        self.footer = ChatFooter(self.frame)
        self.stop_button, self.phrase_button = QPushButton(self.frame), QPushButton(self.frame)
        self.stop_button.setObjectName("connectedAgentStop")
        self.phrase_button.setObjectName("connectedAgentPhrase")
        self.send_button = ChatSubmitButton(self.frame)
        self.send_button.bind_composer(self.field)
        self.attach_button = ChatIconButton("attach", self.frame)
        self.attach_button.setObjectName("connectedAgentAttach")
        self.attach_button.setVisible(attachments is not None)
        self.footer.add(self.attach_button, leading=True)
        self.dictation = (MessageDictation(self.field, recorder, self.frame, send_button=self.send_button)
                          if recorder is not None else None)
        if self.dictation is not None:
            self.footer.add(self.dictation.button, leading=True)
            self.dictation.recording_changed.connect(self._lock)
            self.dictation.refused.connect(self.say)
        self.footer.add(self.phrase_button, leading=True, priority=1)
        self.footer.add(self.stop_button)
        self.footer.add(self.send_button)
        for widget in (self.recipient_label, self.hint_label, self.mode_row, self.field, self.notice_label):
            self.frame.content_layout.addWidget(widget)
        self.frame.content_layout.addWidget(self.footer)
        for widget in (self.stopped_row, self.successor_row, self.mode_row, self.notice_label, self.stop_button,
                       self.phrase_button):
            widget.hide()
        self.send_button.set_available(False)

        self.transcript.command_activated.connect(self._carry_out)
        self.send_button.send_requested.connect(self._send)
        self.field.textChanged.connect(self.notice_label.hide)
        self.mode_cancel_button.clicked.connect(self._leave_mode)
        self.resume_button.clicked.connect(lambda: self._command(self._messages.resume(self._id)))
        self.stop_button.clicked.connect(lambda: self._command(self._messages.stop(self._id)))
        self.hand_over_button.clicked.connect(lambda: self._decide(self._messages.hand_over))
        self.keep_button.clicked.connect(lambda: self._decide(self._messages.keep))
        self.phrase_button.clicked.connect(self._copy_phrase)
        self._messages.written.connect(self._written)
        self._messages.done.connect(self._done)
        self._messages.refused.connect(self._refused)
        self._timer = QTimer(self)
        self._timer.setInterval(READ_INTERVAL_MS)
        self._timer.timeout.connect(self._read)
        self.retranslate_ui()

    def _row(self, name: str) -> tuple[QWidget, QLabel, QPushButton]:
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 0, 0, 0)
        label, button = QLabel(row), QPushButton(row)
        label.setWordWrap(True)
        button.setObjectName(name)
        layout.addWidget(label, 1)
        layout.addWidget(button)
        return row, label, button

    def retranslate_ui(self) -> None:
        self.stopped_label.setText(self.tr("Агент остановлен: сам он новую работу не начнёт. Сообщения ждут."))
        self.resume_button.setText(self.tr("Продолжить"))
        self.hand_over_button.setText(self.tr("Отдать диалог"))
        self.keep_button.setText(self.tr("Оставить"))
        self.mode_cancel_button.setText(self.tr("Отмена"))
        self.attach_button.set_label(QCoreApplication.translate("AgentWorkspaceWindow", "Приложить выделенное"))
        self.stop_button.setText(self.tr("Остановить"))
        self.stop_button.setToolTip(self.tr(
            "Закрыть задачу агента в Screph и отозвать начатые сообщения. В своём окне агент может отвечать дальше."))
        self.phrase_button.setText(self.tr("Скопировать фразу"))
        self.phrase_button.setToolTip(self.tr("Вставьте её в чат агента, и он прочтёт ожидающее сообщение."))
        if self._state:
            self._show()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()
        self._read()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()

    # -- the dialogue

    def show_conversation(self, conversation_id: str) -> None:
        if conversation_id == self._id:
            return
        if self.dictation is not None:
            self.dictation.leave(partial(self._keep_words, self._id))
        self._drop_mode(keep_text=True)
        self._drafts[self._id] = self.field.toPlainText()
        self._id, self._state, self._rows = conversation_id, {}, {}
        # Forget pending reads and actions of the previous dialogue, including late failures.
        # A pending send still owns its draft until the service has accepted it.
        self._reading, self._stale = 0, False
        self._commands.clear()
        self.recipient_label.setText(self.tr("Открываем диалог…"))
        self.hint_label.clear()
        self.say("")
        for control in (self.stopped_row, self.successor_row, self.stop_button, self.phrase_button):
            control.hide()
        self.field.show_draft(self._drafts.pop(conversation_id, ""))
        self.transcript.clear()
        self._lock()
        self._read()

    @property
    def recipient(self) -> MessageRecipient | None:
        """The agent of the dialogue; None until it is read."""
        return self._state.get("recipient")

    @property
    def editing(self) -> bool:
        """The field holds an earlier message, not the next one."""
        return bool(self._edited)

    def draft_pending(self) -> bool:
        return bool(self.field.toPlainText() or any(self._drafts.values()))

    def hidden_draft(self) -> str:
        """The conversation of an unsent text while this page is not on the screen or shows another one."""
        return next((code for code, text in ((self._id, self.field.toPlainText()), *self._drafts.items()) if text), "")

    def _keep_words(self, conversation_id: str, words: str) -> None:
        """Words dictated for a draft that has left the field meanwhile."""
        if conversation_id != self._id:
            self._drafts[conversation_id] = "\n\n".join(filter(None, (self._drafts.get(conversation_id), words)))
        elif self._edited:
            self._kept = "\n\n".join(filter(None, (self._kept, words)))
        else:
            self.field.append_text(words)

    def _written(self, conversation_id: str) -> None:
        if conversation_id == self._id:
            self.changed.emit()
            if self.isVisible():
                self._read()

    def _read(self) -> None:
        if not self._id:
            return
        if self._reading:
            self._stale = True
        else:
            self._reading = self._messages.read(self._id)

    def _done(self, ticket: int, result: Any) -> None:
        if ticket == self._reading:
            self._reading = 0
            if result["conversation_id"] != self._id:
                self._stale = True
            else:
                self._state = result
                self._rows = {row["id"]: row for row in result["rows"]}
                self._show()
            if self._stale:
                self._stale = False
                self._read()
        elif ticket == self._sending:
            self._sending = 0
            if self._attachments is not None:
                self._attachments.sent()
            if self._sent_from != self._id:
                self._drafts.pop(self._sent_from, None)
            else:
                if not self._edited:
                    self.field.clear()
                self._leave_mode()
                self.transcript.scroll_to_latest()
            self._lock()
        else:
            self._commands.discard(ticket)

    def _refused(self, ticket: int, reason: str) -> None:
        if ticket == self._reading:
            self._reading, self._stale = 0, False
        elif ticket == self._sending:
            self._sending = 0
            if self._attachments is not None:
                self._attachments.kept()
            self._lock()
            if self._sent_from != self._id:
                return
        elif ticket in self._commands:
            self._commands.discard(ticket)
        else:
            return
        self.say(reason)

    def _show(self) -> None:
        messages, recipient = self._state["messages"], self._state["recipient"]
        if self._edited and messages[self._edited]["state"] != QUEUED and not self._sending:
            self._leave_mode(keep_text=True)
            self.say(self.tr("Агент уже получил это сообщение. Текст остался в поле: отправьте исправление "
                             "новым сообщением."))
        if self._answered and not self._state["questions"][self._answered] and not self._sending:
            self._leave_mode()
            self.say(self.tr("Вопрос уже закрыт. Текст остался в поле, его можно отправить обычным сообщением."))
        self.transcript.set_messages(self._transcript())
        self.recipient_label.setText(self.tr("Кому: {agent}").format(
            agent=" · ".join(filter(None, (recipient.agent, recipient.chat_name)))))
        self.field_changed.emit()
        self.hint_label.setText(recipient.hint)
        self.stopped_row.setVisible(self._state["stopped"])
        successor = self._state["successor"]
        self.successor_label.setText(successor.question if successor else "")
        self.successor_row.setVisible(successor is not None)
        self.stop_button.setVisible(not self._state["stopped"] and (bool(self._state["task_id"]) or any(
            item["state"] in (DELIVERED, RECEIVED) for item in messages.values())))
        self.phrase_button.setVisible(recipient.asleep and not self._state["stopped"]
                                      and not general_stop().active() and bool(self._waiting()))
        self._lock()

    def _waiting(self) -> list[str]:
        return [identity for identity, item in self._state["messages"].items() if item["state"] == QUEUED]

    def say(self, text: str) -> None:
        self.notice_label.setText(text)
        self.notice_label.setVisible(bool(text))

    # -- writing

    def _lock(self) -> None:
        self.field.setReadOnly(bool(self._sending))
        recording = self.dictation is not None and self.dictation.recording
        self.send_button.set_available(bool(self._state) and not self._sending and not recording)
        self.mode_cancel_button.setEnabled(not self._sending)

    def _send(self) -> None:
        if self._edited:
            self._leaves(self._messages.edit(self._id, self._edited, self.field.toPlainText()))
        elif self._attachments is not None and self._attachments.filled:
            self._attachments.send(self._send_new)
        else:
            self._send_new()

    def _send_new(self, objects: Sequence[Mapping[str, Any]] = (), images: Sequence[Mapping[str, Any]] = ()) -> None:
        self._leaves(self._messages.send(self._state["recipient"], self.field.toPlainText(), answers=self._answered,
                                         objects=objects, images=images))

    def _leaves(self, ticket: int) -> None:
        self._sending, self._sent_from = ticket, self._id
        self._lock()

    def _begin(self, *, edited: str = "", answered: str = "") -> None:
        if edited and self.dictation is not None:
            self.dictation.leave(partial(self._keep_words, self._id))
        self._leave_mode(keep_text=True)
        self._edited, self._answered = edited, answered
        if edited:
            self._kept = self.field.toPlainText()
            self.field.show_draft(self._rows[edited]["content"])
            self.mode_label.setText(self.tr("Изменение сообщения № {number}").format(number=_number(edited)))
        else:
            question = " ".join(self._rows[answered]["content"].split())
            self.mode_label.setText(self.tr("Ответ на вопрос: {question}").format(
                question=question if len(question) <= 120 else question[:119] + "…"))
        self.mode_row.show()
        self.field_changed.emit()
        self.field.setFocus()

    def leave_edit(self) -> None:
        """The next message needs the field; the changed text joins its draft. One being saved leaves by itself."""
        if self._edited and not self._sending:
            self._leave_mode(keep_text=True)

    def _leave_mode(self, _checked: bool = False, *, keep_text: bool = False) -> None:
        self._drop_mode(keep_text=keep_text)
        self.field_changed.emit()

    def _drop_mode(self, *, keep_text: bool) -> None:
        if self._edited:
            text = self.field.toPlainText()
            if not keep_text or text == self._rows[self._edited]["content"]:
                text = ""
            self.field.show_draft("\n\n".join(filter(None, (self._kept, text))))
        self._edited = self._answered = self._kept = ""
        self.mode_row.hide()

    def _command(self, ticket: int) -> None:
        self._commands.add(ticket)

    def _decide(self, command: Callable[[str, Successor], int]) -> None:
        self.successor_row.hide()
        self._command(command(self._id, self._state["successor"]))

    def _copy_phrase(self) -> None:
        if waiting := self._waiting():
            QApplication.clipboard().setText(waking_phrase(self._id, int(_number(waiting[0]))))
            self.say(self.tr("Фраза скопирована. Вставьте её в чат агента."))

    def _carry_out(self, message_id: str, command: str) -> None:
        if command == "edit":
            self._begin(edited=message_id)
        elif command == "answer":
            self._begin(answered=message_id)
        elif command == "withdraw":
            self._command(self._messages.withdraw(self._id, message_id))
        elif command == "dismiss":
            self._command(self._messages.dismiss_question(self._id, message_id))
        else:
            open_link(command, parent=self, report=self.say, objects=self._objects(message_id),
                      files=self._state["files"], images=self._rows[message_id]["metadata"].get("images", ()))

    # -- reading

    def _objects(self, message_id: str) -> list[Mapping[str, Any]]:
        """Of a message, or of the one a reply belongs to."""
        row = self._rows.get(message_id)
        if row is not None and row["kind"] == "agent_reply":
            row = self._rows.get(row["metadata"]["message_id"])
        return row["metadata"]["objects"] if row is not None else []

    def _transcript(self) -> list[TranscriptMessage]:
        shown, task_rows = [], []
        for row in self._state["rows"]:
            if row["kind"] not in ("agent_message", "agent_reply"):
                task_rows.append(row)
                continue
            shown += self._task_messages(task_rows)
            task_rows = []
            if row["kind"] == "agent_message":
                shown.append(self._sent(row))
            elif row["content"].strip() or row["metadata"]["results"]:
                shown.append(self._reply(row))
        return shown + self._task_messages(task_rows)

    def _task_messages(self, rows: list[Mapping[str, Any]]) -> list[TranscriptMessage]:
        """What the task of the agent has written: its aim, the answers of actions and the outcome."""
        shown = []
        for message, row in ((message, self._rows[message.id]) for message in transcript_messages(rows)):
            if row["metadata"].get("input_channel") == "control":
                message = replace(message, role="assistant", label=self._heading(row, self.tr("начал задачу")))
            elif message.role == "assistant":
                message = replace(message, label=self._heading(row))
            shown.append(message)
        return shown

    def _heading(self, row: Mapping[str, Any], *about: str, who: str = "") -> str:
        time = clock(datetime.fromisoformat(row["created_at"]))
        return " · ".join((f"{who or self._state['recipient'].agent}, {time}", *filter(None, about)))

    def _sent(self, row: Mapping[str, Any]) -> TranscriptMessage:
        item = self._state["messages"][row["id"]]
        actions = [(self.tr("Изменить"), "edit")] if item["state"] == QUEUED else []
        if item["state"] in (QUEUED, DELIVERED, RECEIVED):
            actions.append((self.tr("Отозвать"), "withdraw"))
        return TranscriptMessage(
            row["id"], "user", self._heading(
                row, "№ " + _number(row["id"]), self.tr("ответ на вопрос") if item["answers"] else "",
                self._state_name(row, item), self._receipts(item["changes"]), who=self.tr("Вы")),
            row["content"], actions=tuple(actions),
            objects=attached_links(row["metadata"]))

    def _state_name(self, row: Mapping[str, Any], item: Mapping[str, Any]) -> str:
        text = state_caption(item["state"], sent_at=row["created_at"], taken_at=item["taken_at"])
        last = self._state["last_call"]
        if item["state"] == RECEIVED and item["taken_at"] and last:
            # the program cannot know whether a silent agent works on
            text += ", " + self.tr("последнее обращение {time}").format(time=clock(last))
        return text

    def _receipts(self, changes) -> str:
        """One count per recorded action, never an inference about individual objects."""
        counts = Counter(status for _action, status in changes)
        captions = []
        for status, words in (
                ("applied", self.tr("применено {count}")),
                ("blocked", self.tr("заблокировано {count}")),
                ("failed", self.tr("с ошибкой {count}"))):
            if count := counts.pop(status, 0):
                captions.append(words.format(count=count))
        if counts:
            captions.append(self.tr("исход неизвестен {count}").format(count=sum(counts.values())))
        return " · ".join(captions)

    def _reply(self, row: Mapping[str, Any]) -> TranscriptMessage:
        said, text = row["metadata"], row["content"]
        waits = said["outcome"] == QUESTION and self._state["questions"].get(row["id"], False)
        about = {WORKING: self.tr("взялся"), DECLINED: self.tr("отказался")}.get(said["outcome"], "")
        if said["needs"]:
            text += "\n\n" + self.tr("Нужно: {needs}").format(needs="; ".join(said["needs"]))
            messages = self._state["messages"]
            answer = next((key for key in reversed(messages) if messages[key]["answers"] == row["id"]), None)
            if answer and (count := len(self._objects(answer))):
                delivery = self._state_name(self._rows[answer], messages[answer])
                text += "\n\n" + self.tr("Приложено объектов — {count}").format(count=count) + " · " + delivery
        message = self._state["messages"].get(said["message_id"])
        if message and message["changes"] and said["outcome"] != WORKING:
            text += "\n\n" + self.tr("Действия в Screph") + " · " + self._receipts(message["changes"])
        names, addresses = {}, {}
        for item in self._objects(row["id"]):
            names[item["number"]] = object_name(item)
            if address := item.get("address"):
                names[address] = object_name(item)
                addresses[item["number"]] = address
        objects = []
        seen = set()
        for result in said["results"]:
            ref = result["object"]
            title = self._outcome(result, names)
            identity = (addresses.get(ref, ref), title)
            if identity in seen:
                continue
            seen.add(identity)
            kind = "address" if isinstance(ref, str) else "object"
            objects.append((title, f"{kind}:{ref}"))
        objects += [(item["label"], f"address:{item['address']}") for item in said["objects"]]
        return TranscriptMessage(
            row["id"], "assistant", self._heading(row, self.tr("ждёт ответа") if waits else about), text,
            objects=tuple(objects),
            actions=((self.tr("Ответить"), "answer"), (self.tr("Не отвечать"), "dismiss")) if waits else ())

    def _outcome(self, result: Mapping[str, Any], names: Mapping[int | str, str]) -> str:
        name = names.get(result["object"], str(result["object"]))
        if result["status"] == "done":
            text = self.tr("{object} — выполнено со слов агента").format(object=name)
        else:
            text = self.tr("{object} — пропущено: {reason}").format(object=name, reason=result.get("reason", ""))
        if frames := result.get("frames"):
            text += " " + self.tr("(кадры: {frames})").format(frames=", ".join(map(str, frames)))
        return text


def _number(message_id: str) -> str:
    return message_id.rpartition("-")[2]
