"""The person's messages in the window of the Screph agent: while it works they wait and are given in order.

The rules and the state are those of ``MessageQueue``. This part asks it for the next request when
the window is free, and shows in the dialogue what has become of every message.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import logging
from typing import Any, Mapping, Sequence

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
from shiboken6 import isValid

from ai_agent.chat.image_payload import MAX_IMAGE_COUNT, MAX_IMAGE_PIXELS
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from ai_agent.conversations.message_log import QUEUED, WITHDRAWN, MessageRefused
from ai_agent.conversations.message_queue import (
    ALL_STOPPED, FAILED, INTERRUPTED, STOPPED, Batch, MessageMark, MessageQueue)
from ai_agent.conversations.native_history import history_needs_consent, takes_images
from ai_agent.conversations.service import ConversationProject, conversation_service
from ai_agent.conversations.store import ConversationStore
from ai_agent.conversations.subject import of_open_project
from ai_agent.settings_access import AIAgentSettingsAccess, agent_refusal
from ui_common.agent_chat.rendering import TranscriptMessage

from .changed_objects import ChangedObjects
from .chat_canvas import ChatCanvases
from .execution_surface import selected_surface
from .message_captions import REVIEW, clock, state_caption, with_review
from .message_links import attached_links, open_link

# Requests which the person has not typed here, and the next request of the queue itself.
_OTHER_CHANNELS = frozenset({"continuation", "control", "coordination", "external", "queue"})
_AGES_MS, _TOGETHER_MS = 60_000, 50
# Beside those of the queue itself: why the window does not begin what waits.
_DISABLED, _CODEX, _OTHER_PROJECT, _OTHER_FRAME, _HISTORY = (
    "disabled", "codex", "other_project", "other_frame", "history")

logger = logging.getLogger(__name__)


class QueuedMessages(QObject):
    _changed = Signal()  # a row was written, also by the thread of an executor

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self._queue: MessageQueue | None = None
        self._left: dict[str, MessageQueue] = {}  # dialogues off the screen: pictures live only in memory
        self._batch: Batch | None = None          # the request that is being made from the queue
        self._adopts_selection = False
        self._ending = False
        self._project: ConversationProject | None = None  # the open one when the person wrote what waits
        self._edited = ""
        self._kept = ""  # the draft that waits while an earlier message is edited

        views = window.views
        chat = views.composer_frame.parentWidget()
        self.held_row, self.held_label, self.resume_button = _row(chat, "agentWorkspaceResume")
        chat.layout().insertWidget(chat.layout().indexOf(views.composer_frame), self.held_row)
        self.edit_row, self.edit_label, self.cancel_edit_button = _row(
            views.composer_frame, "agentWorkspaceCancelEdit")
        views.composer_frame.content_layout.insertWidget(0, self.edit_row)
        self.resume_button.clicked.connect(self.go_on)
        self.cancel_edit_button.clicked.connect(lambda: self._dictates() or self.leave_edit())
        views.transcript_view.command_activated.connect(self._carry_out)
        self._canvases = ChatCanvases(views.transcript_view)
        self._changed_objects = ChangedObjects(self._metadata)
        views.mark_messages, views.takes_messages = self.shown, self.available

        self._settling, self._reading, self._ages = QTimer(self), QTimer(self), QTimer(self)
        for timer, interval, handler in ((self._settling, 0, self.settle),
                                         (self._reading, _TOGETHER_MS, self._read_marks),
                                         (self._ages, _AGES_MS, self._read_marks)):
            timer.setInterval(interval)
            timer.setSingleShot(timer is not self._ages)
            timer.timeout.connect(handler)
        self._changed.connect(self._reading.start, Qt.ConnectionType.QueuedConnection)
        self.retranslate_ui()

    @property
    def queue(self) -> MessageQueue | None:
        """Of the dialogue on screen; None when its messages go another way or it is only read."""
        window, queue = self.window, self._queue
        if (window.history_read_only or window._controlled_attached or getattr(window, "_coordination_managed", False)
                or getattr(window, "_coordination_history_read_only", False)):
            self._let_go()
            return None
        if queue is None or queue.store is not window.store:
            self._let_go()
            queue = self._left.pop(window.store.session_id, None)
            if queue is None:
                queue = MessageQueue(window.store, self._announce)
            else:
                queue.reopen(window.store)
            self._queue = queue
        return queue

    def _let_go(self) -> None:
        if self._queue is not None:
            self.leave()
            if self._queue.waiting:
                self._left[self._queue.store.session_id] = self._queue
            self._queue = None

    def _announce(self) -> None:
        if isValid(self):  # an executor can outlive the window
            self._changed.emit()

    def available(self) -> bool:
        """A message may be sent whatever the agent does now."""
        return self.queue is not None and not self.codex_leads()

    # -- the person writes

    def accept(self, text: str, input_channel: str, *, objects: Sequence[Mapping] = (),
               images: Sequence = ()) -> bool | None:
        """Put a message behind what is ahead of it. None: nothing is, a request may begin with it at once.

        One with objects always comes here, for only the queue keeps them: None says that it cannot.
        """
        window, queue = self.window, self.queue
        if queue is None or input_channel in _OTHER_CHANNELS or self.codex_leads():
            return None
        late = window.has_live_task() or bool(queue.waiting) or queue.held == ALL_STOPPED
        if not (late or objects):
            return None
        if getattr(window, "_sends_by_itself", False):
            if queue.has_open(text):
                return True  # the program repeats one request for every new region
            if queue.held:
                window.views.status_label.setText(self.tr(
                    "Повторяемый запрос не отправлен: все агенты остановлены.") if queue.held == ALL_STOPPED
                    else self.tr("Повторяемый запрос не отправлен: сообщения этого чата ждут кнопки «Продолжить»."))
                return False
        try:
            context, attached = window._context_payload(), window.views.frame_attachment
            consent = window._resolve_artifact_consent_for_turn(
                window.with_own_picture(context) if window.takes_own_picture
                else attached.consent_context(context)).as_dict()
            if queue is not self.queue:
                return False  # the question of consent was open when the dialogue changed
            allowed = consent["artifact_consent_granted"] or not consent["require_artifact_consent"]
            if not (text or objects or allowed and attached.frames):
                window.views.status_label.setText(self.tr(
                    "Для отправки изображения без текста разрешите его передачу."))
                return False
            pictures = self._attached() if allowed else ()
            together = (*pictures, *images)
            if (len(together) > MAX_IMAGE_COUNT
                    or sum(picture.width * picture.height for picture in together) > MAX_IMAGE_PIXELS):
                window.views.status_label.setText(self.tr(
                    "Сообщение не отправлено: кадры и картинки объектов не помещаются в один запрос. "
                    "Уберите часть картинок."))
                return False
            self._note_project(queue)
            queue.send(text, objects=objects, images=images, late=late, pictures=pictures, metadata={
                "surface": context.get("source", "workspace"), "input_channel": input_channel,
                "competence": context.get("competence", "agent"), "project_path": context.get("project_path", ""),
                "artifact_consent": consent, "skills": list(window.skills_controller.selected_paths(text)),
            })
        except (ValueError, RuntimeError, OSError) as error:
            window.views.status_label.setText(str(error))
            return False
        if objects:
            window.attachments.sent()
        self.clear_draft(text)
        window.task_submitted.emit(text)
        if window.has_live_task():
            window.views.status_label.setText(self.tr("Сообщение ждёт своей очереди. Работа агента не прервана."))
        self.settle(adopt_selection=True)
        return True

    def receive(self, text: str, *, objects: Sequence[Mapping] = (), images: Sequence = (),
                channel: str = "text") -> str:
        """Take a message the person has written in another window, and give its id.

        They have seen its pictures there, so nothing is asked here. The field of this window, the
        message being edited in it and the subject of the dialogue stay as they are.
        """
        window, queue = self.window, self.queue
        context = window._context_payload()
        self._note_project(queue)
        row = queue.send(text, objects=objects, images=images, late=window.has_live_task() or bool(queue.waiting),
                         metadata={
                             "surface": context.get("source", "workspace"), "input_channel": channel,
                             "competence": context.get("competence", "agent"),
                             "project_path": context.get("project_path", ""),
                             "skills": list(window.skills_controller.selected_paths(text))})
        try:
            self.settle()
        except Exception:  # the message is in the dialogue: a refusal would make the person send it twice
            logger.exception("agent.message_queue.not_begun session=%s", queue.store.session_id)
        return row["id"]

    def _attached(self) -> tuple:
        """The pictures of the field that go with the message; a chat which takes its own makes a new one each time."""
        return () if self.window.takes_own_picture else tuple(self.window.views.frame_attachment.frames)

    def clear_draft(self, text: str) -> None:
        """The dialogue has the message now. The field accepts typing meanwhile, and a task may come from outside it."""
        views = self.window.views
        views.frame_attachment.clear()
        if views.task_edit.toPlainText().strip() == text:
            views.task_edit.clear()

    def _carry_out(self, message_id: str, command: str) -> None:
        if command == REVIEW:
            self.window.views.region_review().start()
        elif command not in ("edit", "withdraw"):  # what is attached opens in any dialogue, also one that is only read
            open_link(command, parent=self.window, report=self.window.views.status_label.setText,
                      objects=self._objects(message_id), images=self._metadata(message_id).get("images", ()),
                      files=self.window.store.paths.attachment_files_dir)
        elif self.queue is None:
            return
        elif command == "edit":
            self._begin_edit(message_id)
        else:
            self._withdraw(message_id)

    def _metadata(self, message_id: str) -> Mapping[str, Any]:
        return self.window.views.messages.get(message_id, {}).get("metadata") or {}

    def _objects(self, message_id: str) -> tuple[Mapping[str, Any], ...]:
        return *self._metadata(message_id).get("objects", ()), *self._changed_objects.of(message_id)

    def _dictates(self) -> bool:
        """The words of a recording belong to the text which is in the field now."""
        dictation = self.window.views.dictation
        if dictation is None or not dictation.recording:
            return False
        self.window.views.status_label.setText(self.tr("Сначала завершите диктовку."))
        return True

    def _begin_edit(self, message_id: str) -> None:
        if self._dictates():
            return
        self.leave_edit(keep_text=True)
        field = self.window.views.task_edit
        self._edited, self._kept = message_id, field.toPlainText()
        field.show_draft(self.queue.text(message_id))
        self.retranslate_ui()
        self.edit_row.show()
        self.window.follow_field()
        field.setFocus()

    @property
    def editing(self) -> bool:
        """The field holds an earlier message, not the next one."""
        return bool(self._edited)

    def save_edit(self) -> bool:
        """The field held an earlier message, and it is back in its place. False: the field is an ordinary draft."""
        if not self._edited:
            return False
        text = self.window.views.task_edit.toPlainText().strip()
        try:
            if text:
                self.queue.edit(self._edited, text)
                self.leave_edit()
        except MessageRefused:
            self._edit_is_late()
        except OSError as error:
            self.window.views.status_label.setText(str(error))
        return True

    def _edit_is_late(self) -> None:
        self.leave_edit(keep_text=True)
        self.window.views.status_label.setText(self.tr(
            "Агент уже получил это сообщение. Текст остался в поле: отправьте исправление новым сообщением."))

    def leave_edit(self, *, keep_text: bool = False) -> None:
        """Back to the draft that was in the field before. ``keep_text`` adds the changed text to it."""
        if not self._edited:
            return
        field = self.window.views.task_edit
        text = field.toPlainText()
        if not keep_text or text == self._queue.text(self._edited):
            text = ""
        field.show_draft("\n\n".join(filter(None, (self._kept, text))))
        self._edited = self._kept = ""
        self.edit_row.hide()
        self.window.follow_field()

    def _withdraw(self, message_id: str) -> None:
        window = self.window
        try:
            ends = self.queue.withdraw(message_id)
        except MessageRefused:  # answered while the person was about to click
            window.views.status_label.setText(self.tr("Сообщение отозвать не удалось: агент уже ответил на него."))
            return
        except OSError as error:
            window.views.status_label.setText(str(error))
            return
        if message_id == self._edited:
            self.leave_edit(keep_text=True)
        if ends:
            self._ending = True
            try:
                window.stop_task()
            finally:
                self._ending = False
        self.schedule()

    @Slot()
    def go_on(self) -> None:
        self._project = conversation_service().project
        try:
            self.queue.go_on()
        except OSError as error:
            self.window.views.status_label.setText(str(error))
            return
        self.settle(adopt_selection=True)

    # -- requests of the window

    def _note_project(self, queue: MessageQueue) -> None:
        if not queue.waiting or not self.window.has_live_task():
            self._project = conversation_service().project

    def follow_project(self, previous: ConversationProject, path: str) -> None:
        """The project the messages are about got another file."""
        if self._project == previous:
            self._project = ConversationProject(path=path)

    def schedule(self) -> None:
        """Look at the state again when the present handler has done its part."""
        self._settling.start(0)

    @Slot()
    def settle(self, *, adopt_selection: bool = False) -> None:
        """Close what has broken off and begin the next request. ``adopt_selection``: the person asks for it now."""
        window, queue = self.window, self.queue
        if queue is not None and self._batch is None and not window.has_live_task():
            if queue.opener and queue.held == ALL_STOPPED:
                self.stop()  # The stop ended the request before this window heard of it.
            elif queue.opener:
                queue.fail(window._task_state.phase)
            if queue.waiting and not queue.held:
                if held := self._must_ask(queue, adopt_selection):
                    queue.hold(held)
                else:
                    self._start(queue, adopt_selection)
        self._show()

    def _must_ask(self, queue: MessageQueue, adopt_selection: bool) -> str:
        """Why the next request would not be what the person meant when writing."""
        if reason := self._blocked():
            return reason
        if (self._project is not None and self._project != conversation_service().project
                and self.window.context is not None and of_open_project(self.window.context)):
            return _OTHER_PROJECT
        return "" if adopt_selection or self._still_shown(queue.next_pictures) else _OTHER_FRAME

    def _start(self, queue: MessageQueue, adopt_selection: bool) -> None:
        self._batch, self._adopts_selection = queue.next_batch(current=self._still_shown), adopt_selection
        if self._batch is None:
            return  # All agents have been stopped at this very moment, by a key or by another program.
        if self._batch.consent is None and not adopt_selection and self._history_asks():
            self._batch = None
            queue.hold(_HISTORY)
            return
        try:
            if (not self.window.submit_task_text(self._batch.text, input_channel="queue")
                    and queue.held != ALL_STOPPED):
                queue.fail("not_started")
        finally:
            self._batch = None

    def _still_shown(self, pictures: Sequence) -> bool:
        try:
            for picture in pictures:
                self.window.runtime.require_current_canvas_frame(picture)
        except (ValueError, RuntimeError):
            return False
        return True

    @property
    def follows_the_work(self) -> bool:
        """The request begins by itself after the earlier one: it is about the same subject."""
        return self._batch is not None and not self._adopts_selection

    @property
    def pictures(self) -> tuple | None:
        """Of the messages in the request; None when it takes those of the field."""
        return None if self._batch is None or self.window.takes_own_picture else self._batch.pictures

    @property
    def typed(self) -> tuple[str, tuple] | None:
        """What Stop returns to the field: the words of the messages without their numbers, and the pictures.

        None: the request is not from the queue. Nothing of a message with objects comes back: it
        would be without them.
        """
        if self._batch is None:
            return None
        rows = [self.queue.row(item) for item in self._batch.ids]
        if any(row["metadata"].get("objects") or row["metadata"].get("images") for row in rows):
            return "", ()
        return "\n\n".join(filter(None, (row["content"] for row in rows))), self.pictures or ()

    @property
    def consent(self) -> bool | None:
        """What the person allowed when sending the messages; None: they are here and have not been asked yet."""
        if self._batch is None or self._batch.consent is None and self._adopts_selection:
            return None
        return bool(self._batch.consent)

    def begin(self, request, *, text: str, input_channel: str, metadata: Mapping[str, Any]):
        """The user's message of a new request, and the request with the port through which it gets later ones."""
        window, queue, batch = self.window, self.queue, self._batch
        if queue is None or self.codex_leads() or (batch is None and input_channel in _OTHER_CHANNELS):
            if queue is not None and queue.opener:
                queue.fail("replaced")
            return window.store.append_message(role="user", content=text, metadata=dict(metadata)), request
        with queue.store.writing_messages():  # a message that is written has its request, or neither exists
            if batch is None:
                row = queue.send(text, metadata={**metadata, "skills": list(request.selected_skill_paths)},
                                 pictures=self._attached() if request.transient_images else ())
                ids, notes = (row["id"],), queue.notes((row["id"],))
            else:
                ids, notes = batch.ids, batch.notes
                row = queue.row(ids[-1])
                request = replace(request, selected_skill_paths=batch.skills)
                if batch.pictures and not request.transient_images:  # the settings have changed meanwhile
                    queue.lose_pictures(ids)
            return row, _with_messages(request, queue.begin(request.request_id, ids), notes)

    def rejoin(self, request):
        """The task goes on after a decision or a job, with what the person has written meanwhile."""
        queue, state = self.queue, self.window._task_state
        if queue is None or not queue.opener:
            return request
        turn, text, notes = queue.join()
        state.request = replace(state.request, text=text)
        return _with_messages(replace(request, text=text), turn, notes)

    def not_started(self, text: str, input_channel: str) -> None:
        """A request could not begin. Its message is in the dialogue already, so the field does not keep a copy."""
        queue, state = self.queue, self.window._task_state
        if queue is None or not queue.opener or input_channel in _OTHER_CHANNELS - {"continuation", "queue"}:
            return
        if state.live:
            state.block_continuation()
        queue.fail("not_started")
        if input_channel not in _OTHER_CHANNELS:
            self.clear_draft(text)

    def answer(self, phase: str, **message: Any) -> dict[str, Any]:
        """Write the agent's message. The final one answers everything the task was given."""
        queue = self.queue
        if queue is None or not queue.opener or phase not in ("completed", "awaiting_confirmation"):
            return self.window.store.append_message(**message)
        if phase == "completed":
            return queue.answer(**message)
        queue.pause()
        return self.window.store.append_message(**message)

    def returns_draft(self, message_id: str | None) -> bool:
        """Only what Stop has withdrawn comes back to the field; the rest waits in the dialogue itself."""
        queue = self.queue
        mark = queue.marks().get(message_id) if queue is not None else None
        return mark is None or mark.stopped

    def stop(self) -> None:
        if self.queue is not None and not self._ending:
            try:
                self.queue.stop(everyone=self.queue.held == ALL_STOPPED)
            except OSError:  # the work ends all the same, and its messages wait as after a failure
                logger.exception("agent.message_queue.stop_failed session=%s", self.queue.store.session_id)

    def reject(self) -> None:
        if self.queue is not None:
            self.queue.reject()

    def leave(self) -> None:
        """The window closes or turns to another dialogue."""
        self.leave_edit(keep_text=True)
        if self._queue is not None:
            self._queue.leave()

    # -- changes to the project

    @property
    def withdrawal_unread(self) -> bool:
        return self.queue is not None and self.queue.withdrawal_unread

    def change(self, request: ActionRequest, competence: str, apply, *, by_person: bool) -> ActionResult:
        """Apply a change, unless the agent has not learnt yet that its message has been withdrawn."""
        queue = self.queue
        try:
            task = queue.begin_change(by_person=by_person) if queue is not None else ""
        except MessageRefused as refused:
            return ActionResult.blocked(
                kind=request.kind, competence=competence, code=f"agent.{refused.code}",
                message=self.tr("Действие не применено: сообщение отозвано, и агент об этом ещё не узнал."))
        if not task:
            return apply()
        status = "unknown"
        try:
            result = apply()
            status = ActionStatus(result.status).value
            return result
        finally:
            try:
                queue.record_change(task, request.kind, status)
            except OSError:  # the change is made whether or not the agent will read about it
                logger.exception("agent.message_queue.change_not_recorded action=%s", request.kind)

    # -- what the window shows

    @property
    def reason(self) -> str:
        """Why the messages wait for the person; "" when nothing waits or it goes on by itself."""
        window, queue = self.window, self.queue
        if queue is None or not queue.waiting:
            return ""
        return queue.held or ("" if window.has_live_task() else self._blocked())

    def _blocked(self) -> str:
        if agent_refusal(AIAgentSettingsAccess(self.window.runtime.settings_manager).load(), reading=True):
            return _DISABLED
        return _CODEX if self.codex_leads() else ""

    def codex_leads(self) -> bool:
        """The person has handed new requests of this dialogue to the application Codex."""
        window = self.window
        return (window._chat_execution.external is not None
                or selected_surface(window._agent_settings_manager(), conversation=window.store) == "codex_desktop")

    @Slot()
    def _read_marks(self) -> None:
        if self._edited and self.queue is not None and self.queue.marks()[self._edited].state != QUEUED:
            self._edit_is_late()
        self._show(changed=True)

    def _show(self, *, changed: bool = False) -> None:
        reason = "" if self.reason == ALL_STOPPED else self.reason  # the window has one row about all agents
        if reason in (_DISABLED, _CODEX) and not self._blocked():
            reason = "over"
        self.held_label.setText({
            "": "", STOPPED: self.tr("Агент остановлен: сам он новую работу не начнёт. Сообщения ждут."),
            FAILED: self.tr("Работа прервалась, ответа нет. Сам агент её не продолжит. Сообщения ждут."),
            INTERRUPTED: self.tr("Диалог закрыли раньше, чем агент ответил. Сам он не продолжит. Сообщения ждут."),
            _DISABLED: self.tr("Агент выключен в настройках. Сообщения ждут."),
            _CODEX: self.tr("Новые запросы сейчас получает Codex. Вернитесь в Screph, чтобы продолжить. "
                            "Сообщения ждут."),
            "over": self.tr("Сообщения ждут: сам агент новую работу не начнёт."),
            _OTHER_PROJECT: self.tr("Сообщения написаны для другого проекта. Кнопка «Продолжить» отправит их "
                                    "для проекта, который открыт сейчас."),
            _OTHER_FRAME: self.tr("Кадр на Canvas сменился. Кнопка «Продолжить» отправит сообщение без картинки."),
            _HISTORY: self.tr("В истории этого диалога есть изображения. Кнопка «Продолжить» спросит, можно ли "
                              "ещё раз передать их модели. Сообщения ждут."),
        }[reason])
        changed = changed or self.held_row.isHidden() == bool(reason)
        self.held_row.setVisible(bool(reason))
        waits = self.queue is not None and bool(self.queue.waiting)
        if waits != self._ages.isActive():
            self._ages.start() if waits else self._ages.stop()
        if changed or waits:  # the marks say what a message waits for
            self.window._refresh_transcript_view()

    def shown(self, messages: list[TranscriptMessage]) -> list[TranscriptMessage]:
        """The messages of the person with their objects, numbers, states and commands."""
        queue, rows, shown = self.queue, self.window.views.messages, []
        marks = queue.marks() if queue is not None else {}
        for message in messages:
            row = rows.get(message.id, {})
            if message.role == "user" and (links := attached_links(self._metadata(message.id))):
                message = replace(message, objects=links, content=row["content"])
            shown.append(self._marked(message, marks[message.id]) if message.id in marks else message)
        worked = next((place for place in reversed(range(len(shown)))
                       if shown[place].role == "assistant" and shown[place].activity), None)
        if worked is not None:
            shown[worked] = with_review(shown[worked], self.window.views.region_review())
        return self._canvases.with_places(self._changed_objects.shown(shown), self._objects,
                                          self.window.views.decisions.offered())

    def _marked(self, message: TranscriptMessage, mark: MessageMark) -> TranscriptMessage:
        actions = [(self.tr("Изменить"), "edit")] if mark.state == QUEUED else []
        if mark.open:
            actions.append((self.tr("Отозвать"), "withdraw"))
        if not (mark.late or mark.pictures_lost or mark.state == WITHDRAWN or mark.open and not mark.in_work):
            return replace(message, actions=tuple(actions))  # it began a request at once: nothing to explain
        state = mark.state if mark.in_work or not mark.open else QUEUED
        about = (f"{message.label}, {clock(datetime.fromisoformat(mark.sent))}",
                 state == QUEUED and self._waits_for(mark)
                 or state_caption(state, sent_at=mark.sent, taken_at=mark.taken),
                 self.tr("без картинки") if mark.pictures_lost else "")
        return replace(message, label=" · ".join(filter(None, about)), actions=tuple(actions),
                       details="\n".join(filter(None, (f"№ {mark.number}", message.details))))

    @property
    def written_at(self) -> str:
        """When the person last wrote in this dialogue; "" when they have not."""
        return max((mark.sent for mark in self.queue.marks().values()), default="")

    @property
    def takes_pictures(self) -> bool:
        """Whether the settings let the pictures of a message go to the agent of this dialogue."""
        return takes_images(AIAgentSettingsAccess(self.window.runtime.settings_manager).load(),
                            ConversationStore(self.window.store).read()["backend_id"])

    def _history_asks(self) -> bool:
        """The engine would repeat images of its own history, and only the person can allow it in this window."""
        row = ConversationStore(self.window.store).read()
        if not history_needs_consent(row):
            return False
        settings = AIAgentSettingsAccess(self.window.runtime.settings_manager).load()
        return settings.require_artifact_consent and takes_images(settings, row["backend_id"])

    def reads(self, message_id: str = "") -> tuple[str, bool]:
        """When the agent reads the message and whether to offer the model connections."""
        if message_id:
            mark = self.queue.marks()[message_id]
            if mark.in_work or not mark.open:
                return self.tr("прочтёт сразу"), False
            return self._waits_for(mark) or self.tr("прочтёт на ближайшем шаге"), False
        if self.queue.held == ALL_STOPPED:
            return self.tr("ждёт кнопки «Разрешить продолжить»"), False
        if not self.window.has_live_task():  # what a stop of this agent or a failure holds goes on with a new message
            if self._history_asks():
                return self.tr("ждёт вашего разрешения в диалоге"), False
            issue = self.window.views.model_access.access.issue
            return issue or self.tr("прочтёт сразу"), bool(issue)
        return self._needs_first() or (
            self.tr("прочтёт на ближайшем шаге, а с картинками — после текущей работы") if self.queue.joinable
            else self.tr("ждёт конца текущей работы")), False

    def _waits_for(self, mark: MessageMark) -> str:
        if reason := self.reason:
            return (self.tr("ждёт кнопки «Разрешить продолжить»") if reason == ALL_STOPPED
                    else self.tr("ждёт вашего разрешения в диалоге") if reason == _HISTORY
                    else self.tr("ждёт кнопки «Продолжить»"))
        return self._needs_first() or ("" if mark.joins else self.tr("ждёт конца текущей работы"))

    def _needs_first(self) -> str:
        """What the present task waits for itself."""
        window = self.window
        phase = window._task_state.phase
        if phase == "awaiting_confirmation":
            return (self.tr("ждёт вашего ответа на вопрос агента") if window._task_interaction.pending
                    else self.tr("ждёт вашего решения по карточке"))
        if phase == "awaiting_job":
            return self.tr("ждёт конца обработки")
        return ""

    def retranslate_ui(self) -> None:
        self.resume_button.setText(self.tr("Продолжить"))
        self.cancel_edit_button.setText(self.tr("Отмена"))
        if self._edited:
            self.edit_label.setText(self.tr("Изменение сообщения № {number}").format(
                number=self.queue.marks()[self._edited].number))
        if self._queue is not None:
            self._show()


def _with_messages(request, turn, notes: Sequence[str]):
    return replace(request, messages=turn, metadata={**request.metadata, "message_notes": list(notes)})


def _row(parent: QWidget, name: str) -> tuple[QWidget, QLabel, QPushButton]:
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(8, 0, 0, 0)
    label, button = QLabel(row), QPushButton(row)
    label.setWordWrap(True)
    button.setObjectName(name)
    layout.addWidget(label, 1)
    layout.addWidget(button)
    row.hide()
    return row, label, button


__all__ = ["QueuedMessages"]
