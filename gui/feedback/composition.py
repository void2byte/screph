"""Thin window hooks; all feedback behavior belongs to its own owners."""

import weakref
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QTabWidget
from shiboken6 import isValid

from application_plugins.window_kinds import is_adjustable
from gui.program_changes.start_notice import StartNotice
from ui_common.feedback_shortcuts import ATTACH_CONTEXT
from .workspace import get_feedback_workspace


class FeedbackWindowBinding(QObject):
    def __init__(self, window, workspace, shortcut_service, surface_id, can_start=None):
        super().__init__(window)
        self.workspace = workspace
        self.window = window
        self.surface_id = surface_id
        self._retranslate_components = None
        workspace.register_surface(window, surface_id, can_start)
        self.menu = window.menuBar().addMenu("")
        self.menu.setObjectName("feedbackMenu")
        self.attach_action = QAction(self)
        self.attach_action.setObjectName("feedbackAttachContextAction")
        self.attach_action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.attach_action.triggered.connect(self.begin)
        self.menu.addAction(self.attach_action)
        shortcut_service.bind(self.attach_action, ATTACH_CONTEXT)
        self.review_action = QAction(self)
        self.review_action.setObjectName("feedbackOpenDraftAction")
        self.review_action.triggered.connect(self.open_draft)
        self.menu.addAction(self.review_action)
        self.current_action = QAction(self)
        self.current_action.setObjectName("feedbackAttachSelectionAction")
        self.current_action.triggered.connect(lambda: workspace.attach_current(window))
        self.menu.addAction(self.current_action)
        self.region_action = QAction(self)
        self.region_action.setObjectName("feedbackAttachRegionAction")
        self.region_action.triggered.connect(lambda: workspace.begin_region(window))
        self.menu.addAction(self.region_action)
        self.view_action = QAction(self)
        self.view_action.setObjectName("feedbackAdjustViewAction")
        self.view_action.triggered.connect(self.adjust_view)
        self.menu.addAction(self.view_action)
        self.menu.aboutToShow.connect(self._update_actions)
        # A quiet entry next to the menu, only while an answer is unread.
        self.reply_action = QAction(self)
        self.reply_action.setObjectName("feedbackUnreadReplyAction")
        self.reply_action.triggered.connect(lambda: workspace.show_support(window))
        window.menuBar().addAction(self.reply_action)
        workspace.unread_replies_changed.connect(self._show_unread_replies)
        window.installEventFilter(self)
        from .header_controls import install_feedback_header

        self.header_controls = install_feedback_header(window, workspace.quick_feedback)
        self.retranslate_ui()

    def begin(self):
        if not self.workspace.begin(self.window):
            self.window.statusBar().showMessage(self.tr("Завершите текущее действие перед выбором объектов."), 5000)

    def open_draft(self):
        self.workspace.show_review(self.window)

    def adjust_view(self):
        from application_plugins.view_adjustments import view_adjustments
        from application_plugins.view_chooser import choose_control

        if (not self.workspace.picker.can_start_for(self.window)
                or not choose_control(self.window, view_adjustments(self.workspace.settings_manager))):
            self.window.statusBar().showMessage(self.tr("Завершите текущее действие перед выбором элемента."), 5000)

    def _update_actions(self):
        self.current_action.setEnabled(self.workspace.picker.has_provider(self.window))
        self.view_action.setVisible(is_adjustable(self.window))

    def retranslate_ui(self):
        self.menu.setTitle(self.tr("Контекст интерфейса"))
        self.attach_action.setText(self.tr("Приложить объекты"))
        self.review_action.setText(self.tr("Открыть черновик"))
        self.current_action.setText(self.tr("Приложить текущее выделение"))
        self.region_action.setText(self.tr("Приложить область окна…"))
        self.view_action.setText(self.tr("Настроить вид…"))
        self.reply_action.setText(self.tr("Ответ разработчика"))
        self.reply_action.setToolTip(self.tr("Открыть чат с новым ответом разработчика"))
        self._show_unread_replies(self.workspace.unread_replies)
        self._update_actions()
        if self._retranslate_components is not None:
            self._retranslate_components()

    def _show_unread_replies(self, count):
        self.reply_action.setVisible(count > 0)

    def set_component_translator(self, callback):
        self._retranslate_components = callback
        callback()

    def eventFilter(self, watched, event):
        # During Qt model/widget churn PySide can reuse a foreign wrapper.
        # Its native type() is not QEvent.type() and must not be dereferenced.
        if not isinstance(event, QEvent) or not isValid(event):
            return False
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        return False


def install_feedback(window, settings_manager, *, surface_id, can_start=None):
    existing = getattr(window, "_feedback_binding", None)
    if existing is not None:
        return existing.workspace
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service

    workspace = get_feedback_workspace(settings_manager)
    window._feedback_binding = FeedbackWindowBinding(
        window, workspace, get_shortcut_service(settings_manager),
        f"{surface_id}:{uuid4().hex}", can_start,
    )
    return workspace


def install_account_feedback(window):
    workspace = install_feedback(window, window.settings_manager, surface_id="settings")

    def open_agent_settings():
        window.open_ai_agent_settings()
        window.showNormal() if window.isMinimized() else window.show()
        window.raise_()
        window.activateWindow()

    workspace.configure_agent_setup(open_agent_settings, lambda: window.external_agent_connection_requested.emit())
    workspace.configure_support(window.auth_manager, available=window.account_page.support_available)
    window.account_page.support_session_provider = workspace.support_session
    window.account_page.support_view_configurator = lambda view: bind_chat_context(view, workspace)
    def translate_components():
        workspace.picker.register_component(window.nav_list, "settings.navigation", QCoreApplication.translate("MainWindow", "Разделы настроек"))
        workspace.picker.register_component(window.search_widget, "settings.search", QCoreApplication.translate("MainWindow", "Поиск настроек"))
        workspace.picker.register_component(window.account_page.tabs, "account.sections", QCoreApplication.translate("MainWindow", "Личный кабинет"))

    window._feedback_binding.set_component_translator(translate_components)
    return workspace


def bind_chat_context(view, workspace):
    from .review import ContextReview
    from .draft_actions import FeedbackDraftActions

    review = ContextReview(workspace, view.message_edit, view)
    view.feedback_draft_actions = FeedbackDraftActions(view.draft_actions_menu, workspace)
    forward = QAction(view)
    forward.setObjectName("feedbackForwardToAgentAction")
    view.draft_actions_menu.addAction(forward)
    def forward_to_agent():
        source = view.window()
        workspace.show_review(None if source is workspace._dialog else source)
        workspace._dialog.choose_agent()

    forward.triggered.connect(forward_to_agent)
    view.draft_actions_menu.aboutToShow.connect(
        lambda: forward.setText(QCoreApplication.translate("FeedbackWindow", "Передать Агенту…")))
    forward.setText(QCoreApplication.translate("FeedbackWindow", "Передать Агенту…"))
    view.context_review = review
    review.status_changed.connect(view._set_status)
    review.images_busy_changed.connect(view._update_send_state)
    view.enable_context_links()
    chat_ref = weakref.ref(view)
    owner_ref = weakref.ref(view.window())

    def return_to_chat(ids):
        chat = chat_ref()
        owner = owner_ref()
        if (chat is None or owner is None or not isValid(chat) or not isValid(owner)
                or getattr(chat, "_detached", False)):
            return False
        if owner is workspace._dialog and not owner.isVisible():
            workspace.show_review()
        if not owner.isVisible():
            return False
        account_page = getattr(owner, "account_page", None)
        if account_page is not None:
            if (not isValid(account_page)
                    or account_page.support_widget is not chat):
                return False
            page_index_for = getattr(owner, "_page_index_for_attr", None)
            select_page = getattr(owner, "_select_page_index", None)
            if callable(page_index_for) and callable(select_page):
                page_index = page_index_for("account_page")
                if page_index < 0:
                    return False
                select_page(page_index)
            if not account_page.open_section("support"):
                return False
        else:
            tabs = chat.parentWidget()
            if isinstance(tabs, QTabWidget) and tabs.indexOf(chat) >= 0:
                tabs.setCurrentWidget(chat)
        if not chat.isVisible():
            return False
        if ids:
            chat.insert_context_references(ids)
        chat.message_edit.setFocus()
        owner.raise_()
        owner.activateWindow()
        return True

    def begin_from_chat():
        chat = chat_ref()
        if chat is not None and isValid(chat):
            owner = chat.window()
            primary = (workspace._last_window() if workspace._last_window is not None
                       else None) if owner is workspace._dialog else owner
            workspace.begin(primary, origin_chat=chat, return_to_origin=return_to_chat)

    def begin_region_from_chat():
        chat = chat_ref()
        if chat is not None and isValid(chat):
            owner = chat.window()
            primary = (workspace._last_window() if workspace._last_window is not None
                       else None) if owner is workspace._dialog else owner
            workspace.begin_region(primary, origin_chat=chat, return_to_origin=return_to_chat)

    def review_change(number):
        chat = chat_ref()
        if chat is not None and isValid(chat):
            workspace.program_changes.review(number, chat.window())

    review.pick_requested.connect(begin_from_chat)
    review.region_requested.connect(begin_region_from_chat)
    view.attach_context_requested.connect(begin_from_chat)
    view.pending_media_preview_requested.connect(workspace.media_capture.show_descriptor)
    view.image_preview_requested.connect(workspace.media_capture.show_received)
    view.change_review_requested.connect(review_change)
    chat_layout = view.chat_group.layout()
    chat_layout.insertWidget(chat_layout.indexOf(view.request_strip) + 1,
                             StartNotice(workspace.program_changes, view.chat_group))
    workspace.quick.register_composer(view, return_to_chat)
    return review
