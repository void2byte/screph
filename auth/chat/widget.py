"""Support chat view: one conversation, one shared draft, one line of state."""

import logging
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from feedback.draft import MAX_DELIVERY_TEXT, MAX_TEXT
from feedback.text_references import reference_ids
from ui_common import notifications
from ui_common.compact_icons import set_compact_icon
from ui_common.literal_text import literal_text
from ui_common.palette import make_secondary
from ui_common.support_message_edit import SupportMessageEdit
from settings_modules.support_chat_schema import CHECK_REPLIES_KEY

from .api import SupportChatApiError, validate_attachment_path
from .composer_parts import AttachmentChip, SendNotice
from .context_panel import ContextDeliveryPanel
from .header import ElidedHeaderLabel
from .images import save_pasted_image
from .message_history import MessageHistory
from .request_card import SupportRequestCard
from .request_composer import AiConsent, RequestKindSelector
from .request_deletion import DeletionPanel
from .request_strip import RequestStrip
from .server_selector import SupportChatServerSelector
from .session import SupportChatSession, pasted_images_dir
from .styles import COLORS, composer_style, primary_button_style

logger = logging.getLogger(__name__)

SEND_OPERATIONS = frozenset({"chat.send", "chat.submit-context", "chat.submit-context-media"})
MIN_EDITOR_HEIGHT = 52
MAX_EDITOR_HEIGHT = 150
# The counter appears only when the limit is close enough to matter.
COUNTER_FROM = MAX_DELIVERY_TEXT - 500


class DeveloperSupportChatWidget(QWidget):
    thread_loaded = Signal(dict)
    attach_context_requested = Signal()
    pending_media_preview_requested = Signal(object)
    image_preview_requested = Signal(QImage)
    change_review_requested = Signal(int)

    def __init__(self, *, auth_manager, settings_manager, parent: QWidget | None = None,
                 session: SupportChatSession | None = None):
        super().__init__(parent)
        self.auth_manager = auth_manager
        self.settings_manager = settings_manager
        self._owns_session = session is None
        self.session = session or SupportChatSession(
            auth_manager=auth_manager, settings_manager=settings_manager, parent=self,
        )
        self.controller = self.session.controller
        self.context_review = None  # Set by the feedback workspace once objects can be attached.
        self._current_thread: dict[str, Any] | None = self.session.thread
        self._warning_once_messages: dict[str, str] = {}
        self._polling_suspended = self.session.polling_suspended
        self._manual_refresh_pending = False
        self._restore_focus = False
        self._detached = False

        self._init_ui()
        self._connect_session()
        self.session.attach_view(self)
        self._sync_draft()
        if self._current_thread is not None:
            self._render_thread(self._current_thread)
            self._show_conversation_state()
            self._show_requests()
        self._handle_busy_changed(self.session.busy)
        if self.session.polling_suspended:
            self._suspend_polling(self.session.suspension_message)

    def _init_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        self.chat_group = QFrame(self)
        self.chat_group.setObjectName("supportChatGroup")
        group_layout = QVBoxLayout(self.chat_group)
        group_layout.setSpacing(8)
        group_layout.addLayout(self._build_header())

        self.delivery_panel = ContextDeliveryPanel(self.session, self)
        self.delivery_panel.media_preview_requested.connect(self.pending_media_preview_requested)
        group_layout.addWidget(self.delivery_panel)
        self.deletion_panel = DeletionPanel(self.session, self)
        group_layout.addWidget(self.deletion_panel)

        self.request_strip = RequestStrip(self)
        group_layout.addWidget(self.request_strip)

        self.history = MessageHistory(self.session.attachments, self)
        self.history.image_activated.connect(self._open_received_image)
        self.history.request_card_created.connect(self._connect_request_card)
        self.request_strip.activated.connect(self.history.show_request)
        self.scroll_area = self.history.scroll_area
        self.messages_layout = self.history.messages_layout
        self.empty_label = self.history.empty_label
        group_layout.addWidget(self.history, 1)

        self.notice = SendNotice(self.chat_group)
        self.notice.confirmed.connect(self.session.review_draft_for_current_account)
        group_layout.addWidget(self.notice)
        group_layout.addWidget(self._build_composer())
        root_layout.addWidget(self.chat_group)

        self.message_edit.textChanged.connect(self._draft_text_changed)
        self._update_send_state()
        self._update_mode_text()
        self._update_static_texts()

    def _build_header(self):
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        self.header_title = QLabel(self.chat_group)
        self.header_title.setObjectName("supportChatTitle")
        self.header_title.setStyleSheet("font-weight: bold;")
        header.addWidget(self.header_title)
        self.mode_label = ElidedHeaderLabel(preferred_chars=14, minimum_chars=4, parent=self.chat_group)
        self.mode_label.setObjectName("supportChatMode")
        self.mode_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        make_secondary(self.mode_label)
        header.addWidget(self.mode_label)
        self.server_selector = SupportChatServerSelector(self.session, self)
        header.addWidget(self.server_selector)
        self.status_label = ElidedHeaderLabel(preferred_chars=16, minimum_chars=4, parent=self.chat_group)
        self.status_label.setObjectName("supportChatStatus")
        make_secondary(self.status_label, "font-size: 11px;")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.status_label, 1)
        self.refresh_button = QToolButton(self.chat_group)
        self.refresh_button.setObjectName("supportChatRefresh")
        self.refresh_button.setAutoRaise(True)
        self.refresh_button.clicked.connect(self.reload_thread)
        header.addWidget(self.refresh_button)
        from application_test_lab.context_help import DemoHelpButton
        self.demonstration_help_button = DemoHelpButton("feedback", self.settings_manager, self.chat_group)
        header.addWidget(self.demonstration_help_button)
        self.menu_button = QToolButton(self.chat_group)
        self.menu_button.setObjectName("supportChatMenuButton")
        self.menu_button.setAutoRaise(True)
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_button.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        self.menu = QMenu(self.menu_button)
        self.menu.setObjectName("supportChatMenu")
        self.menu.aboutToShow.connect(self._update_menu)
        self.menu_button.setMenu(self.menu)
        self.check_replies_action = self.menu.addAction("")
        self.check_replies_action.setObjectName("supportChatCheckReplies")
        self.check_replies_action.setCheckable(True)
        self.check_replies_action.triggered.connect(
            lambda checked: self.settings_manager.set_setting(CHECK_REPLIES_KEY, bool(checked)))
        self.delete_action = self.menu.addAction("")
        self.delete_action.setObjectName("supportChatAskDeletion")
        self.delete_action.triggered.connect(lambda: self.deletion_panel.ask())
        header.addWidget(self.menu_button)
        return header

    def _update_menu(self):
        self.check_replies_action.setChecked(bool(
            self.settings_manager.get_setting(CHECK_REPLIES_KEY, True)) if self.settings_manager else True)
        self.check_replies_action.setEnabled(self.settings_manager is not None)
        self.delete_action.setVisible(self.session.deletion[0] is not None)
        self.delete_action.setEnabled(self.deletion_panel.available)

    def _build_composer(self):
        self.composer = QFrame(self.chat_group)
        self.composer.setObjectName("supportChatComposer")
        self.composer.setStyleSheet(composer_style())
        self.composer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self.composer)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        self.attachment_chip = AttachmentChip(self.composer)
        self.attachment_chip.removed.connect(self._clear_selected_file)
        layout.addWidget(self.attachment_chip)

        self.message_edit = SupportMessageEdit(self.composer)
        self.message_edit.setFrameShape(QFrame.Shape.NoFrame)
        self.message_edit.accept_images = True
        self.message_edit.image_offered.connect(self._accept_offered_image)
        self.message_edit.limit_exceeded.connect(lambda: self._set_status(
            self.tr("Ссылка не вставлена: превышен предел сообщения. Снимки доступны в меню поля «Вставить ссылку на выбранный объект».")))
        self.message_edit.insertion_position_lost.connect(lambda: self._set_status(
            self.tr("Текст в месте вставки изменился. Установите курсор и повторите выбор объектов.")))
        self.message_edit.installEventFilter(self)
        self.message_edit.document().documentLayout().documentSizeChanged.connect(self._fit_editor)
        layout.addWidget(self.message_edit)
        self.facts_label = ElidedHeaderLabel(preferred_chars=40, minimum_chars=8, parent=self.composer)
        self.facts_label.setObjectName("supportChatComputerFacts")
        make_secondary(self.facts_label, "font-size: 11px;")
        layout.addWidget(self.facts_label)
        self.ai_consent = AiConsent(self.session, self.composer)
        layout.addWidget(self.ai_consent)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        self.attach_button = QToolButton(self.composer)
        self.attach_button.setObjectName("supportChatAttachImageButton")
        self.attach_button.setAutoRaise(True)
        self.attach_button.clicked.connect(self._choose_file)
        actions.addWidget(self.attach_button)
        self.context_button = QToolButton(self.composer)
        self.context_button.setObjectName("supportChatAttachContextButton")
        self.context_button.setAutoRaise(True)
        self.context_button.clicked.connect(self.attach_context_requested.emit)
        actions.addWidget(self.context_button)
        self.draft_actions_button = QToolButton(self.composer)
        self.draft_actions_button.setObjectName("supportChatDraftActionsButton")
        self.draft_actions_button.setAutoRaise(True)
        self.draft_actions_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.draft_actions_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.draft_actions_menu = QMenu(self.draft_actions_button)
        self.draft_actions_menu.setObjectName("supportChatDraftActionsMenu")
        self.draft_actions_button.setMenu(self.draft_actions_menu)
        self.review_scope_action = self.draft_actions_menu.addAction("")
        self.review_scope_action.setObjectName("supportChatReviewDraftAction")
        self.review_scope_action.triggered.connect(self.session.review_draft_for_current_account)
        self.review_scope_action.setVisible(self.session.scope_review_required)
        actions.addWidget(self.draft_actions_button)
        actions.addStretch()
        self.counter_label = QLabel(self.composer)
        self.counter_label.setObjectName("supportChatCounter")
        make_secondary(self.counter_label, "font-size: 11px;")
        self.counter_label.hide()
        actions.addWidget(self.counter_label)
        self.request_kind = RequestKindSelector(self.session, self.composer)
        actions.addWidget(self.request_kind)
        self.send_button = QPushButton(self.composer)
        self.send_button.setObjectName("supportChatSend")
        self.send_button.setStyleSheet(primary_button_style())
        self.send_button.clicked.connect(self._send_message)
        actions.addWidget(self.send_button)
        layout.addLayout(actions)
        self._fit_editor()
        return self.composer

    def _session_connections(self):
        return (
            (self.session.thread_loaded, self._handle_thread_loaded),
            (self.session.thread_reset, self._handle_thread_reset),
            (self.session.message_sent, self._handle_message_sent),
            (self.session.error_occurred, self._handle_chat_error),
            (self.session.busy_changed, self._handle_busy_changed),
            (self.session.draft_changed, self._sync_draft),
            (self.session.scope_review_changed, self._handle_scope_review_changed),
            (self.session.account_state_changed, self._handle_account_state_changed),
            (self.session.server_target_changed, self._handle_server_target_changed),
            (self.session.requests_changed, self._show_requests),
            (self.session.request_choice_changed, self._sync_request_choice),
        )

    def _connect_session(self):
        for signal, callback in self._session_connections():
            signal.connect(callback)

    def _disconnect_session(self):
        for signal, callback in self._session_connections():
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass

    def _fit_editor(self, _size=None):
        """The field grows with its text and then scrolls."""
        margins = self.message_edit.contentsMargins()
        height = int(self.message_edit.document().size().height()) + margins.top() + margins.bottom() + 4
        self.message_edit.setFixedHeight(max(MIN_EDITOR_HEIGHT, min(MAX_EDITOR_HEIGHT, height)))

    def _draft_text_changed(self):
        text = self.message_edit.message_text()
        if len(text) > MAX_TEXT:
            with QSignalBlocker(self.message_edit):
                self.message_edit.set_message_text(self.session.draft.text)
            self._set_status(self.tr("Текст превышает предел в {limit} символов. Изменение не принято.").format(limit=MAX_TEXT))
            return
        self.session.set_draft_text(text)
        self._update_send_state()

    def _sync_draft(self):
        text = self.session.draft.text
        if self.message_edit.message_text() != text:
            with QSignalBlocker(self.message_edit):
                self.message_edit.set_message_text(text)
        self.attachment_chip.set_path(self.session.draft.image_file_path)
        leaves = len(self.session.draft.delivery_text)
        self.counter_label.setText(f"{leaves} / {MAX_DELIVERY_TEXT}")
        self.counter_label.setVisible(leaves >= COUNTER_FROM)
        self._update_send_state()

    def enable_context_links(self):
        """Put previously prepared attachments into the existing message once."""
        if not self.session.draft.inline_references:
            linked = reference_ids(self.session.draft.text)
            missing = tuple(item.id for item in self.session.draft.objects if item.id not in linked)
            # Hidden raw snapshots are local recovery data, never sent implicitly.
            self.session.draft.set_inline_references(True)
            if missing:
                from PySide6.QtGui import QTextCursor
                self.message_edit.moveCursor(QTextCursor.MoveOperation.End)
                self.insert_context_references(missing)

    def capture_context_cursor(self):
        self.message_edit.capture_context_cursor()

    def insert_context_references(self, identities):
        by_id = {item.id: item for item in self.session.draft.objects}
        linked = reference_ids(self.session.draft.text)
        return self.message_edit.insert_context_references(tuple(by_id[key] for key in identities if key in by_id and key not in linked))

    def _handle_scope_review_changed(self, _required: bool):
        self.review_scope_action.setVisible(self.session.scope_review_required)
        self._update_send_state()

    def _handle_account_state_changed(self, account_data: dict[str, Any]):
        self._update_mode_text()

    def _handle_server_target_changed(self, _target):
        self._warning_once_messages.clear()
        self._update_mode_text()
        self._set_status(self.tr("Подключаемся к выбранному серверу…"))

    def _handle_thread_reset(self):
        self._current_thread = None
        self._polling_suspended = False
        self.history.clear()
        self._show_requests()
        self._show_empty_text()
        if not self.session.sending:
            self._set_chat_interaction_enabled(True)

    def eventFilter(self, watched, event):
        if watched is self.message_edit:
            if event.type() == QEvent.Type.KeyPress:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier
                ):
                    self._send_message()
                    return True
            elif event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                self.composer.setProperty("active", event.type() == QEvent.Type.FocusIn)
                self.composer.style().polish(self.composer)
        return super().eventFilter(watched, event)

    def set_account_state(self, account_data: dict[str, Any]):
        self.session.set_account_state(account_data)

    def reload_thread(self):
        self._manual_refresh_pending = True
        self._set_status(self.tr("Загружаем переписку..."))
        self.session.refresh(manual=True)

    def _handle_thread_loaded(self, thread: dict[str, Any]):
        self._manual_refresh_pending = False
        messages_changed = self._messages_changed(thread)
        self._current_thread = thread
        self._clear_warning_once_state("reload")
        self._resume_polling_if_needed()
        if messages_changed:
            self._render_thread(thread)
        else:
            logger.debug("Support chat poll returned unchanged messages; render skipped")
        self.thread_loaded.emit(thread)
        self._show_conversation_state()
        self._update_send_state()

    def _handle_message_sent(self, thread: dict[str, Any]):
        self._current_thread = thread
        self._clear_warning_once_state("send")
        self._resume_polling_if_needed()
        self._render_thread(thread, follow=self.session.is_send_origin(self))
        self._set_status(self.tr("Сообщение отправлено"))
        self._update_send_state()

    def _handle_chat_error(self, op: str, payload: dict[str, Any]):
        if op == "attachment.download":
            return  # The image itself offers to repeat its download.
        exc = SupportChatApiError.from_ipc_error(payload)
        is_send = op in SEND_OPERATIONS
        key = "send" if is_send else "reload"
        self._log_warning_once(key, "Support chat operation failed: %s", exc)
        should_show_dialog = is_send or (
            op == "chat.fetch" and self._manual_refresh_pending
        )
        if should_show_dialog and (not is_send or self.session.is_send_origin(self)):
            text = str(exc)
            if op == "chat.send" and exc.retryable and self.session.repeat_is_safe:
                text += "\n\n" + self.tr(
                    "Сообщение осталось в поле ввода. Отправьте его ещё раз: повтор не создаст дубликат.")
            notifications.warning(self, self.tr("Ошибка чата"), literal_text(text))
        if op == "chat.fetch":
            self._manual_refresh_pending = False
        if exc.should_suspend_polling or bool(payload.get("should_suspend_polling")):
            self._suspend_polling(str(exc))
        else:
            self._set_status(str(exc), error=True)
            if op == "chat.fetch" and not (self._current_thread or {}).get("messages"):
                self._show_empty_text()
        if is_send:
            if not self._polling_suspended:
                self._set_chat_interaction_enabled(True)
            self._update_send_state()

    def _handle_busy_changed(self, _busy: bool):
        self.refresh_button.setEnabled(not self.session.busy)
        # Reading the conversation must not take the field away from the person typing.
        self._set_chat_interaction_enabled(not self.session.sending and not self._polling_suspended)

    def _render_thread(self, thread: dict[str, Any], *, follow: bool = False):
        self._show_empty_text()
        self.history.set_messages(list(thread.get("messages") or []),
                                  truncated=bool(thread.get("history_truncated")), follow=follow)
        self._update_mode_text()

    def _messages_changed(self, thread: dict[str, Any]) -> bool:
        if self._current_thread is None:
            return True
        previous = list(self._current_thread.get("messages") or [])
        current = list(thread.get("messages") or [])
        return previous != current

    def _show_requests(self):
        views = self.session.request_views()
        self.history.set_requests(views, (self.session.request_capability() or {}).get("ai"))
        self.request_strip.show_views(views)
        self.deletion_panel.sync()
        self._sync_request_choice()

    def _sync_request_choice(self):
        self.request_kind.sync()
        self.ai_consent.sync()
        self._update_send_state()

    def _connect_request_card(self, card: SupportRequestCard):
        card.action_requested.connect(self.session.act_on_request)
        card.review_requested.connect(self.change_review_requested)
        card.retry_requested.connect(self.session.retry_request)
        card.discard_requested.connect(self.session.discard_request)

    def _show_conversation_state(self):
        """One line answers who acts next; a routine refresh is not news."""
        thread = self._current_thread or {}
        if not thread.get("messages"):
            text = ""
        elif thread.get("status") == "closed":
            text = self.tr("Диалог закрыт. Новое сообщение откроет его снова.")
        elif thread.get("waiting_for_reply"):
            text = self.tr("Ждём ответа разработчика")
        else:
            text = self.tr("Разработчик ответил")
        self._set_status(text)

    def _show_empty_text(self):
        self.history.set_empty_text(self.tr(
            "Сообщений пока нет.\nОпишите вопрос, ошибку или идею. К сообщению можно приложить "
            "изображение и сами элементы интерфейса — разработчик увидит, о чём речь."))

    def _open_received_image(self, url: str):
        if not self.session.attachments.open_full(url, self.image_preview_requested.emit):
            self.session.attachments.request(url)

    def _choose_file(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            self.tr("Выберите файл"),
            "",
            self.tr("Изображения (*.png *.jpg *.jpeg *.gif *.webp *.bmp)"),
        )
        self._attach_images(paths)

    def _attach_images(self, sources: list):
        """Attach local paths or pasted pictures: as objects of the message, or one plain file."""
        for source in sources:
            if isinstance(source, str):
                try:
                    validate_attachment_path(source)
                except SupportChatApiError as exc:
                    notifications.warning(self, self.tr("Ошибка"), str(exc))
                    return
        if not sources or self.context_review is not None and self.context_review.attach_images(sources):
            return
        if len(sources) > 1:
            self._set_status(self.tr("Этот сервер принимает одно изображение в сообщении. Добавлено первое."))
        if isinstance(sources[0], QImage):
            save_pasted_image(sources[0], pasted_images_dir(), self._pasted_image_saved)
        else:
            self.session.set_attachment(sources[0])

    def _accept_offered_image(self, value: object):
        """Dropped files come as a list of paths, a pasted picture as one image."""
        self._attach_images(value if isinstance(value, list) else [value])

    def _pasted_image_saved(self, path: object):
        if self._detached:
            return
        if path is None:
            self._set_status(self.tr("Не удалось вставить изображение."), error=True)
        else:
            self._attach_images([str(path)])

    def _clear_selected_file(self):
        self.session.set_attachment("")

    def _send_message(self):
        if self._blocking_reason():
            self._update_send_state()
            return
        if self.session.send_draft(origin=self) and self.session.busy:
            self._set_chat_interaction_enabled(False)
            self._set_status(self.tr("Отправляем сообщение..."))
        self._update_send_state()

    def _blocking_reason(self) -> str:
        if self.session.scope_review_required:
            return self.tr(
                "Проверьте черновик: он сохранён раньше или для другого получателя. Сейчас это «{recipient}»."
            ).format(recipient=self.mode_label.text())
        refusal = self.session.request_refusal
        if refusal == "too_many_open_requests":
            return self.tr("Открытых запросов уже много. Ответьте на готовое изменение, отзовите один из запросов или отправьте это как вопрос.")
        if refusal and (self.session.draft.image_file_path or self.session.has_context):
            return self.tr("Опишите запрос словами.")
        if self.context_review is not None and self.context_review.images_busy:
            return self.tr("Изображение ещё добавляется.")
        return self.session.context_status if self.session.has_context else ""

    def _update_send_state(self):
        reason = self._blocking_reason()
        has_content = bool(self.session.draft.text.strip() or self.session.draft.image_file_path
                           or self.session.has_context)
        self.send_button.setEnabled(self.message_edit.isEnabled() and not self.session.sending
                                    and not reason and has_content)
        self.send_button.setToolTip(reason or self.tr("Ctrl+Enter"))
        # An object, even the person's own picture, takes facts about the computer along.
        facts = (self.context_review.computer_text()
                 if self.context_review is not None and self.session.has_context else "")
        self.facts_label.setText(facts)
        self.facts_label.setVisible(bool(facts))
        # Before the first answer of the server its abilities are simply not known yet.
        known = self.session.scope_review_required or self.session.thread is not None
        self.notice.show_reason(reason if known else "", action=(
            self.tr("Подтвердить черновик") if self.session.scope_review_required else ""))

    def _update_mode_text(self):
        host = urlsplit(self.controller.base_url).netloc
        if self.session.effective_logged_in:
            self.mode_label.setText(self.tr("Чат аккаунта · {server}").format(server=host))
            self.mode_label.setAccessibleDescription(
                self.tr("Здесь переписка синхронизируется с вашим личным кабинетом на сайте.")
            )
        else:
            self.mode_label.setText(self.tr("Гостевой чат · {server}").format(server=host))
            self.mode_label.setAccessibleDescription(
                self.tr("Без авторизации сообщения попадут в отдельный гостевой раздел и не смешаются с чатами аккаунтов.")
            )
        self.mode_label.setToolTip(
            self.tr("{mode}\n{description}").format(
                mode=self.mode_label.text(),
                description=self.mode_label.accessibleDescription(),
            )
        )

    def _update_static_texts(self):
        self.header_title.setText(self.tr("Чат с разработчиком"))
        self.message_edit.setPlaceholderText(
            self.tr("Напишите сообщение разработчику. Ctrl+Enter для отправки.")
        )
        set_compact_icon(self.attach_button, self.tr("Прикрепить изображение"), glyph="image", tooltip=self.tr(
            "Прикрепить изображение. Его можно также перетащить или вставить из буфера обмена."))
        set_compact_icon(self.context_button, self.tr("Приложить объекты"), glyph="target", tooltip=self.tr(
            "Приложить объекты: покажите мышью элементы программы, о которых вы пишете."))
        # Pointing at the interface is the main feature here, so it keeps its name.
        self.context_button.setText(self.tr("Приложить объекты"))
        self.context_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.context_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.draft_actions_button.setText(self.tr("Черновик"))
        self.draft_actions_button.setAccessibleName(self.tr("Действия с черновиком"))
        self.draft_actions_button.setToolTip(self.tr("Действия с черновиком"))
        self.review_scope_action.setText(self.tr("Подтвердить черновик"))
        set_compact_icon(self.refresh_button, self.tr("Обновить чат"), glyph="refresh")
        set_compact_icon(self.menu_button, self.tr("Действия с перепиской"), glyph="more")
        self.check_replies_action.setText(self.tr("Проверять ответ и отзыв изменений при запуске"))
        self.delete_action.setText(self.tr("Попросить удалить переписку…"))
        self.send_button.setText(self.tr("Отправить"))

    def _set_status(self, text: str, *, error: bool = False):
        self.status_label.setText(text)
        if error:
            self.status_label.setStyleSheet(f"font-size: 11px; color: {COLORS['danger']};")
        else:
            make_secondary(self.status_label, "font-size: 11px;")

    def _log_warning_once(self, key: str, template: str, detail: object):
        message = str(detail)
        if self._warning_once_messages.get(key) == message:
            return
        self._warning_once_messages[key] = message
        logger.warning(template, detail)

    def _clear_warning_once_state(self, *keys: str):
        for key in keys:
            self._warning_once_messages.pop(key, None)

    def _set_chat_interaction_enabled(self, enabled: bool):
        if not enabled and self.message_edit.hasFocus():
            self._restore_focus = True
        self.message_edit.setEnabled(enabled)
        self.attach_button.setEnabled(enabled)
        self.attachment_chip.remove_button.setEnabled(enabled)
        self.request_kind.setEnabled(enabled)
        self.ai_consent.box.setEnabled(enabled)
        if enabled and self._restore_focus:
            self._restore_focus = False
            if self.isActiveWindow():
                self.message_edit.setFocus()
        self._update_send_state()

    def _resume_polling_if_needed(self):
        self._polling_suspended = False
        self._set_chat_interaction_enabled(not self.session.sending)

    def _suspend_polling(self, message: str):
        self._polling_suspended = True
        self._set_chat_interaction_enabled(False)
        self._set_status(message, error=True)
        if not (self._current_thread and self._current_thread.get("messages")):
            self.history.set_empty_text(message)

    def cleanup(self):
        if self._detached:
            return
        self._detached = True
        self.session.detach_view(self)
        self._disconnect_session()
        if self._owns_session:
            self.session.cleanup()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._detached:
            self.session.set_view_visible(self, True)

    def hideEvent(self, event):
        if not self._detached:
            self.session.set_view_visible(self, False)
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.ActivationChange and self.isVisible():
            self.session.view_activation_changed()

    def retranslate_ui(self):
        self.attachment_chip.retranslate_ui()
        self._update_mode_text()
        self._update_static_texts()
        self._show_empty_text()
        self._show_conversation_state()
        self._update_send_state()
