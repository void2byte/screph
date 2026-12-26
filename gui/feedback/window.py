"""One message with the objects of the interface, for any agent or for support."""
from PySide6.QtCore import QEvent, Qt, QSignalBlocker, QTimer
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)
from shiboken6 import isValid

from feedback.agent_message import agent_message
from ui_common.agent_chat.footer import ChatFooter
from ui_common.support_message_edit import reviewed_limit_text
from .local_composer import LocalContextComposer
from .recipients import RecipientBox

REFRESH_SECONDS = 5  # the port to the dialogues asks for it: a hint grows old without any event


class FeedbackWindow(QDialog):
    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace
        self.setObjectName("contextFeedbackWindow")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(680, 690)
        self.chat = None
        root = QVBoxLayout(self)
        recipients = QHBoxLayout()
        self.recipient_label = QLabel(self)
        self.recipient = RecipientBox(self)
        self.recipient_label.setBuddy(self.recipient)
        recipients.addWidget(self.recipient_label)
        recipients.addWidget(self.recipient, 1)
        root.addLayout(recipients)
        self.hint_label = QLabel(self)
        self.hint_label.setObjectName("feedbackRecipientHint")
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hint_label.setWordWrap(True)
        root.addWidget(self.hint_label)
        task_row = QHBoxLayout()
        self.task_label = QLabel(self)
        self.task_kind = QComboBox(self)
        self.task_kind.setObjectName("feedbackAgentTaskKind")
        self.task_kind.addItem("", "program")
        self.task_kind.addItem("", "code")
        self.task_label.setBuddy(self.task_kind)
        task_row.addWidget(self.task_label)
        task_row.addWidget(self.task_kind, 1)
        root.addLayout(task_row)
        self.content_scroll = QScrollArea(self)
        self.content_scroll.setObjectName("feedbackContentScroll")
        self.content_scroll.setWidgetResizable(True)
        self.content = QWidget(self.content_scroll)
        body = QVBoxLayout(self.content)
        body.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(self.content)
        self.local = LocalContextComposer(workspace, self.stack)
        self.editor, self.review, self.pictures = self.local.editor, self.local.review, self.local.pictures
        self.stack.addWidget(self.local)
        self.support_page = QWidget(self.stack)
        self.support_layout = QVBoxLayout(self.support_page)
        self.support_layout.setContentsMargins(0, 0, 0, 0)
        self.offline_label = QLabel(self.support_page)
        self.offline_label.setWordWrap(True)
        self.support_layout.addWidget(self.offline_label)
        self.stack.addWidget(self.support_page)
        body.addWidget(self.stack, 1)
        self.content_scroll.setWidget(self.content)
        root.addWidget(self.content_scroll, 1)
        self.status_label = QLabel(self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        workspace.status_changed.connect(self._set_status)
        self.review.status_changed.connect(self._set_status)
        status = QHBoxLayout()
        status.addWidget(self.status_label, 1)
        self.phrase_button = QPushButton(self)
        self.phrase_button.setObjectName("feedbackCopyPhrase")
        self.phrase_button.clicked.connect(self._copy_phrase)
        self.dialogue_button = QPushButton(self)
        self.dialogue_button.setObjectName("feedbackOpenDialogue")
        self.dialogue_button.clicked.connect(self._open_dialogue)
        self._sent = None  # the last message; what can be done about it stays until the next one is sent
        for button in (self.phrase_button, self.dialogue_button):
            button.hide()
            status.addWidget(button)
        root.addLayout(status)
        self._set_status(self.review.last_status)  # said while the message was being put into the field
        footer = ChatFooter(self)
        from application_test_lab.context_help import DemoHelpButton

        self.local_demo_help = DemoHelpButton("feedback", workspace.settings_manager, self)
        self.demo_help = self.local_demo_help
        footer.add(self.local_demo_help, leading=True)
        self.close_button = QPushButton(self)
        self.close_button.clicked.connect(self.close)
        footer.add(self.close_button, leading=True, priority=2)
        self.setup_button = QPushButton(self)
        self.setup_button.setObjectName("feedbackSetupScrephAgent")
        self.setup_button.clicked.connect(self._setup_agent)
        self.connect_button = QPushButton(self)
        self.connect_button.setObjectName("feedbackConnectAgent")
        self.connect_button.clicked.connect(lambda: workspace.agent_setup[1]())
        self.send_button = QPushButton(self)
        self.send_button.setObjectName("feedbackSendToAgent")
        self.send_button.setDefault(True)
        self.send_button.clicked.connect(self._send)
        footer.add(self.setup_button, priority=1)
        footer.add(self.connect_button, priority=3)
        footer.add(self.send_button)
        self.open_task = QPushButton(self)
        self.open_task.setObjectName("feedbackOpenAgentTask")
        self.open_task.clicked.connect(self._stage_task)
        footer.add(self.open_task)
        self.cancel_task = QPushButton(self)
        self.cancel_task.clicked.connect(self._cancel_handoff)
        self.cancel_task.hide()
        footer.add(self.cancel_task)
        root.addWidget(footer)
        self.recipient.currentIndexChanged.connect(self._recipient_changed)
        self.task_kind.currentIndexChanged.connect(self._task_kind_changed)
        workspace.agent_handoff.busy_changed.connect(self._busy_changed)
        workspace.agent_delivery.busy_changed.connect(self._saving)
        self.pictures.waiting.connect(self._checking)
        self.pictures.confirmed.connect(self._send_with)
        self.pictures.outdated.connect(self._not_sent)
        workspace.agent_delivery.refused.connect(self._not_sent)
        workspace.agent_delivery.sent.connect(self._was_sent)
        workspace.changed.connect(self._draft_changed)
        self.local.recording_changed.connect(self._lock)
        self.review.compose = self._message_for_agent
        self._opening = False  # nobody has seen yet to whom the message goes
        self._begun = False  # the window closed over a message: it goes on to the same recipient
        self._to = None  # whom the message that is leaving goes to
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_SECONDS * 1000)
        self._timer.timeout.connect(self._refresh_again)
        if workspace.agent_delivery.messages is not None:
            workspace.agent_delivery.messages.changed.connect(self._rows_changed)
        self.retranslate_ui()

    @property
    def is_support_destination(self):
        return self.recipient.currentData() == "support"

    def set_recipient(self, recipient):
        index = self.recipient.findData(recipient)
        if index < 0:
            raise ValueError("unknown_context_recipient")
        self.recipient.setCurrentIndex(index)

    @property
    def begun_for(self):
        """To whom the message goes that the person has begun; None before that: the first agent is offered."""
        return self.recipient.currentData() if self.isVisible() or self._begun else None

    def choose_agent(self):
        """The one the person wrote to last."""
        self.recipient.choose_default()
        self._recipient_changed()

    def refresh(self):
        """What changes without an event: who is there, the names of the objects, the settings of the agent."""
        messages = self.workspace.agent_delivery.messages
        if messages is not None:
            messages.refresh()
        self.local.find_microphone()
        self.local.attached.refresh()
        self.pictures.refresh()
        self._show_rows()

    def _refresh_again(self):
        self._opening = False
        self.refresh()

    def _rows_changed(self):
        self._show_rows()
        self._opening = False  # the first rows have come

    def _show_rows(self):
        box, messages = self.recipient, self.workspace.agent_delivery.messages
        if self._opening or box.row is not None or not self._for_code:  # nobody takes over what is for Screph Code
            box.set_rows(messages.rows if messages is not None else ())
        if self._opening and not box.by_person:  # later only a person changes the recipient
            box.choose_default()
        self._show_recipient()

    @property
    def _begins(self):
        """The message begins something, and the person chooses what: a dialogue or work with code."""
        row = self.recipient.row
        return not self.is_support_destination if row is None else row.own and not row.conversation_id

    @property
    def _for_code(self):
        """Screph Code works with its own agent, whatever the settings of the agent of Screph are."""
        return self._begins and self.task_kind.currentData() == "code"

    @property
    def _agent(self):
        """The row of the agent the message goes to, None for support and for Screph Code."""
        return None if self._for_code else self.recipient.row

    def _recipient_changed(self):
        self._set_status("")
        self.workspace.agent_handoff.cancel()
        self._show_recipient()

    def _task_kind_changed(self):
        if self.workspace.agent_handoff.busy:
            self._cancel_handoff()
        self._show_rows()

    def _show_recipient(self):
        support, row, messages = self.is_support_destination, self._agent, self.workspace.agent_delivery.messages
        if support and self.chat is None:
            session = self.workspace.support_session()
            if session is not None:
                from auth.chat.widget import DeveloperSupportChatWidget
                from .composition import bind_chat_context

                self.chat = DeveloperSupportChatWidget(
                    auth_manager=session.controller.auth_manager,
                    settings_manager=self.workspace.settings_manager, session=session,
                    parent=self.support_page)
                self.support_layout.addWidget(self.chat, 1)
                bind_chat_context(self.chat, self.workspace)
                self.offline_label.hide()
        self.stack.setCurrentWidget(self.support_page if support else self.local)
        for page in (self.local, self.support_page):  # the hidden one does not make the window wider
            shown = page is self.stack.currentWidget()
            page.setSizePolicy(QSizePolicy.Policy.Preferred if shown else QSizePolicy.Policy.Ignored,
                               QSizePolicy.Policy.Preferred)
        nobody = (self._begins and not self._for_code and row is None and messages is not None and messages.ready
                  and self.workspace.agent_setup is not None)
        self.task_label.setVisible(self._begins)
        self.task_kind.setVisible(self._begins)
        self.open_task.setVisible(self._for_code)
        self.setup_button.setVisible(nobody or (row is not None and row.configure_model is not None))
        self.connect_button.setVisible(nobody)
        self.send_button.setVisible(row is not None)
        self.pictures.set_agent(*(row.agent, row.takes_pictures) if row is not None else ("",))
        self.local_demo_help.setVisible(not support or self.chat is None)
        self.demo_help = self.chat.demonstration_help_button if support and self.chat else self.local_demo_help
        self._show_sent()
        self._update_hint()

    def _show_sent(self):
        here = self._sent is not None and self.recipient.is_on(self._sent.recipient)
        self.phrase_button.setVisible(here and self._sent.recipient.asleep)
        self.dialogue_button.setVisible(
            here and (self._sent.recipient.own or self.workspace.selector is not None))

    def _draft_changed(self):
        self._set_status("")  # it was about the message as it stood before
        if self.workspace.draft.is_empty:
            self._begun = False
        elif self.recipient.row is not None:
            self._opening = False  # the person writes to the agent they see
        self._update_hint()

    def _setup_agent(self):
        if self._agent is not None and self._agent.configure_model is not None:
            self._agent.configure_model()
        elif self._agent is None and self.workspace.agent_setup is not None:
            self.workspace.agent_setup[0]()

    def _update_hint(self):
        draft, row = self.workspace.draft, self._agent
        self.setup_button.setText(self.tr("Подключения к моделям…") if row is not None and row.configure_model
                                  else self.tr("Настроить агента Screph"))
        self.send_button.setText(self.tr("Отправить без картинок") if self.pictures.refused else self.tr("Отправить"))
        if row is not None:
            text = row.hint
        elif self.is_support_destination or self._for_code:
            text = reviewed_limit_text(draft, for_task=self._for_code)
        else:
            text = (self.tr("Агент Screph выключен. Текст останется в черновике.")
                    if not self.setup_button.isHidden() else "")
        if draft.image_file_path and not self.is_support_destination:
            text += ("\n" if text else "") + self.tr("Файл для поддержки агенту не уйдёт.")
        self.hint_label.setText(text)
        self.hint_label.setVisible(bool(text))

    def _message_for_agent(self):
        if self._agent is None:
            return None
        return agent_message(self.workspace.draft, self.workspace.owners)

    def _send_by_key(self):
        button = self.open_task if self._for_code else self.send_button
        if button.isVisibleTo(self):
            button.click()

    def _send(self):
        self._set_status("")
        if self.workspace.agent_delivery.composed() is not None:
            self._sent, self._to = None, self._agent
            self._show_sent()
            self.pictures.confirm()

    def _send_with(self, pictures):
        self.workspace.agent_delivery.send(self._to, pictures)

    def _checking(self, busy):
        self._sending(busy, self.tr("Проверяю картинки…"))

    def _saving(self, busy):
        self._sending(busy, self.tr("Сохраняю сообщение…"))

    def _sending(self, busy, text):
        self._lock()
        if busy:
            self._set_status(text)
        elif self.isActiveWindow():
            self.editor.setFocus()

    @property
    def leaving(self):
        return self.pictures.checking or self.workspace.agent_delivery.busy

    def _lock(self):
        """A message that is leaving stands still, and words being recognized still belong to this one."""
        leaving = self.leaving
        for widget in (self.local, self.recipient):
            widget.setEnabled(not leaving)
        self.send_button.setEnabled(not leaving and not self.local.recording)
        self.open_task.setEnabled(not leaving and not self.local.recording and not self.workspace.agent_handoff.busy)

    def _not_sent(self, text):
        self.local.attached.refresh()  # shows what is gone, with the button that takes it out
        self._set_status(text)
        self.workspace.show_unsent()

    def _was_sent(self, message):
        self.recipient.follow(message.recipient)
        self.workspace.agent_delivery.messages.refresh()
        self._sent = message
        self._show_recipient()

    def _copy_phrase(self):
        QApplication.clipboard().setText(self._sent.phrase)
        self._set_status(self.tr("Фраза скопирована. Вставьте её в чат агента."))

    def _open_dialogue(self):
        from ui_common.agent_ui_hooks import agent_ui_hooks

        if self._sent.recipient.own:
            self.workspace.agent_delivery.messages.show_own(self._sent.recipient)
        elif (selector := self.workspace.selector) is not None:
            agent_ui_hooks().open_agent_conversation(selector, self._sent.recipient.conversation_id)

    def _stage_task(self):
        self.workspace.agent_handoff.stage()

    def _cancel_handoff(self):
        self.workspace.agent_handoff.cancel()
        self._set_status(self.tr("Передача отменена. Черновик остался на месте."))

    def _busy_changed(self, busy):
        self._lock()
        self.cancel_task.setVisible(busy)

    def ensure_control_visible(self, widget):
        if self.content.isAncestorOf(widget):
            self.content_scroll.ensureWidgetVisible(widget, 12, 12)

    def showEvent(self, event):
        super().showEvent(event)
        self.fit_to_available_screen()
        self._opening = not self._begun
        self._timer.start()
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()
        self._opening, self._begun = False, not self.workspace.draft.is_empty

    def keyPressEvent(self, event):
        # A dialog presses its first button by Enter from any list; here that would remove or send something.
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._send_by_key()

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted():
            if self.workspace.agent_handoff.busy:
                self._cancel_handoff()
            self.workspace.quick.return_to_work()

    def fit_to_available_screen(self):
        origin = self.workspace._last_window() if self.workspace._last_window is not None else None
        screen = origin.screen() if origin is not None and isValid(origin) else self.screen()
        if screen is None:
            return
        available = screen.availableGeometry().adjusted(8, 8, -8, -8)
        frame = self.frameGeometry()
        extra_width = max(0, frame.width() - self.width())
        extra_height = max(0, frame.height() - self.height())
        self.resize(min(self.width(), available.width() - extra_width),
                    min(self.height(), available.height() - extra_height))
        frame = self.frameGeometry()
        frame.moveLeft(max(available.left(), min(frame.left(), available.right() - frame.width() + 1)))
        frame.moveTop(max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1)))
        self.move(frame.topLeft())

    def capture_context_cursor(self):
        if self.is_support_destination and self.chat is not None:
            self.chat.message_edit.capture_context_cursor()
        else:
            self.local.capture_context_cursor()

    def insert_context_references(self, identities):
        if self.is_support_destination and self.chat is not None:
            return self.chat.insert_context_references(identities)
        return self.local.insert_context_references(identities)

    def write(self):
        """The cursor stands in the text, whoever the recipient is."""
        support = self.is_support_destination and self.chat is not None
        (self.chat.message_edit if support else self.editor).setFocus()

    def _set_status(self, text):
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Контекст интерфейса"))
        self.recipient_label.setText(self.tr("Кому:"))
        with QSignalBlocker(self.recipient), QSignalBlocker(self.task_kind):
            self.recipient.retranslate_ui()
            self.task_kind.setItemText(0, self.tr("Работа в основном интерфейсе"))
            self.task_kind.setItemText(1, self.tr("Работа с кодом"))
        self.task_label.setText(self.tr("Тип задачи:"))
        self.task_kind.setAccessibleName(self.tr("Тип задачи Агента"))
        self.open_task.setText(self.tr("Открыть задачу Агента"))
        self.open_task.setToolTip(self.tr("Передать сообщение и выбранный контекст в новую задачу (Ctrl+Enter). Отправка выполняется в самой задаче."))
        self.cancel_task.setText(self.tr("Отменить передачу"))
        self.send_button.setToolTip(self.tr("Отправить сообщение агенту (Ctrl+Enter)"))
        self.connect_button.setText(self.tr("Подключить агента…"))
        self.phrase_button.setText(self.tr("Скопировать фразу"))
        self.phrase_button.setToolTip(self.tr("Вставьте её в чат агента, и он прочтёт ожидающее сообщение."))
        self.dialogue_button.setText(self.tr("Открыть диалог"))
        self.dialogue_button.setToolTip(self.tr("Показать сообщения и ответы в окне Агента"))
        self.close_button.setText(self.tr("Вернуться к работе"))
        self.offline_label.setText(self.tr("Чат поддержки недоступен в этой конфигурации. Выберите Агента или сохраните черновик локально."))
        self.local.retranslate_ui()
        self._show_recipient()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "local"):
            self.retranslate_ui()
