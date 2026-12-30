"""Workspace widget composition and rendering; session and task state stay outside."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import json
from typing import Any, Callable, Mapping, Sequence
from PySide6.QtCore import QCoreApplication, Qt, QUrl, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from llm.ui.usage import UsageSnapshot
from ai_agent.chat.transcript import allows_demonstration_link, transcript_messages
from ai_agent.chat.history_frame_link import frame_url
from ai_agent.model_access import UNCHECKED
from .history_timeline import render_history_timeline
from .message_links import open_link
from ui_common.agent_chat.composer import ChatComposer, ChatComposerFrame, ChatSubmitButton
from ui_common.agent_chat.controls import ChatChoiceCombo, ChatIconButton, ChatMenuButton, ChatSettingsButton
from ui_common.agent_chat.footer import ChatFooter
from ui_common.agent_chat.transcript_view import ChatTranscriptView
from .dialogue_history import AgentHistoryPanel
from ui_common.agents_stop import StopAllAgentsButton
from ui_common.icons import themed_icon
from ui_common.voice_input import MessageDictation
from .action_card import AgentActionRecordList, AgentHintList
from .decision_panel import DecisionPanel
from .frame_attachment import AgentFrameAttachment
from .model_access_watch import ModelAccessWatch
from .task_mode import TaskModeCombo
from .workspace_records import (
    _compact_attachment_record,
    _format_count_map,
)
from .demo_links import DemonstrationLinkHandler
from .workspace_page_menu import WorkspacePageMenu, WorkspaceTabs
from runtime.agent_skills import TaskKind


class StatusLine(QLabel):
    """What the window has to say below the chat; it takes no height while that is nothing."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.hide()

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setVisible(bool(text))

    def clear(self) -> None:
        self.setText("")


class AgentWorkspaceViews(QWidget):
    """Own widgets and display projections without copying workspace model state."""

    frame_requested = Signal(object)
    field_changed = Signal()  # to whom the text of the connected dialogue goes, or what stands in its field
    connected_read = Signal()  # its page shows what the dialogue has now
    reconnect_requested = Signal(object)  # the agent of the connected dialogue has to come back
    explanation_sent = Signal()  # what the person has written in the field is in the dialogue
    connected_changed = Signal()  # the agent of the connected dialogue, or the person, has done something
    _hints_total = 0
    _rest_text = ""

    def __init__(
        self,
        *,
        runtime,
        settings_manager,
        role: str,
        allow_frame_attachment: bool,
        parent=None,
    ):
        super().__init__(parent)
        self._connected_dialogue = False  # a connected agent leads the dialogue on screen
        self.attachments = None  # the objects for the next message, see ``add_attachments``
        self._recorder = None
        self.dictation: MessageDictation | None = None
        self._chat_enabled = True
        # The window with a queue of messages puts its own functions here, see ``QueuedMessages``.
        self.takes_messages: Callable[[], bool] = lambda: False  # also while the agent works
        self.mark_messages: Callable[[list], list] = lambda messages: messages
        self.region_review: Callable[[], Any] = lambda: None  # of the Selector where the window stands
        self._external_reopen_available = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.history_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.history_splitter.setObjectName("agentWorkspaceHistorySplitter")
        self.history_splitter.setChildrenCollapsible(False)
        self.history_panel = AgentHistoryPanel(self.history_splitter)
        self._narrow = False  # in the tab of a panel
        self._column_folded = {False: False, True: True}  # by ``_narrow``: each place has its own
        self._window_columns = [240, 760]
        content = self._content = QWidget(self.history_splitter)
        self.history_splitter.addWidget(self.history_panel)
        self.history_splitter.addWidget(content)
        self.history_splitter.setStretchFactor(0, 0)
        self.history_splitter.setStretchFactor(1, 1)
        self._placed_columns = False
        outer.addWidget(self.history_splitter)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setProperty("screph_keep_spread_row", True)
        self.column_button = ChatIconButton("panel_left", self)
        self.column_button.setObjectName("agentWorkspaceColumn")
        self.column_button.clicked.connect(lambda: self.history_panel.fold(False))
        self.column_button.hide()
        header.addWidget(self.column_button)
        self.title_label = QLabel(self)
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet("font-weight:600; color:palette(window-text);")
        header.addWidget(self.title_label)
        self._task_kind = TaskKind.PROGRAM
        self.task_kind_label = QLabel(self)
        self.task_kind_label.setObjectName("agentWorkspaceTaskKind")
        self.task_kind_label.setStyleSheet("border:1px solid palette(mid); border-radius:4px; padding:3px 7px;")
        header.addWidget(self.task_kind_label)
        header.addStretch(1)
        self.codex_desktop_btn = QPushButton(self)
        self._external_surface = False
        self.codex_desktop_btn.setObjectName("agent_workspace_open_codex")
        header.addWidget(self.codex_desktop_btn)
        self.reopen_codex_btn = QPushButton(self)
        self.reopen_codex_btn.setObjectName("agent_workspace_reopen_codex")
        self.reopen_codex_btn.setEnabled(False)
        self.reopen_codex_btn.hide()
        header.addWidget(self.reopen_codex_btn)
        self.stop_all_button = StopAllAgentsButton(self)
        header.addWidget(self.stop_all_button)
        self.search_button = ChatIconButton("magnifier", self)
        self.search_button.setObjectName("agentWorkspaceSearch")
        header.addWidget(self.search_button)
        self.compact_chat_btn = ChatIconButton("compact_chat", self)  # offered by the menu of the header
        self.compact_chat_btn.setObjectName("agent_workspace_compact_chat")
        self.compact_chat_btn.hide()
        self.usage_button = ChatIconButton("usage", self)
        self.usage_button.setObjectName("agent_workspace_usage_button")
        self.usage_button.clicked.connect(self.usage_requested)
        header.addWidget(self.usage_button)
        self.place_button = ChatIconButton("panel_right", self)
        self.place_button.setObjectName("agentWorkspacePlace")
        self.place_button.hide()
        header.addWidget(self.place_button)
        layout.addLayout(header)

        self.desktop_notice = QLabel(self)
        self.desktop_notice.setObjectName("agentWorkspaceDesktopNotice")
        self.desktop_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.desktop_notice.setWordWrap(True)
        self.desktop_notice.setStyleSheet(
            "background:palette(alternate-base); border:1px solid palette(mid); "
            "border-radius:4px; padding:8px;")
        self.desktop_notice.hide()
        layout.addWidget(self.desktop_notice)

        self.context_chips_label = QLabel(self)
        self.context_chips_label.setTextFormat(Qt.TextFormat.PlainText)

        self.tabs = WorkspaceTabs(self)
        self.tabs.setMinimumWidth(0)
        self.tabs.setDocumentMode(True)
        self.tabs.setStyleSheet("QTabWidget::pane { border: none; }")
        self.tabs.tabBar().setStyleSheet(
            "QTabBar::tab { border: none; border-bottom: 2px solid transparent; "
            "background: transparent; padding: 7px 10px; }"
            "QTabBar::tab:selected { border-bottom-color: palette(highlight); }"
            "QTabBar::tab:hover { background: palette(alternate-base); }"
        )
        layout.addWidget(self.tabs, 1)

        self.chat_pages = QStackedWidget(self.tabs)
        self.connected_chat = None  # made with the first dialogue of a connected agent
        self._open_responders = None
        chat_tab = QWidget(self.chat_pages)
        chat_tab.setMinimumWidth(0)
        chat_layout = QVBoxLayout(chat_tab)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(8)
        self.transcript_view = ChatTranscriptView(chat_tab)
        self.search_button.clicked.connect(self._open_chat_search)
        self._transcript_source_messages: list[Mapping[str, Any]] = []
        self._frame_links = {}
        self.transcript_view.set_allowed_link(
            lambda url: (QUrl(url).toString(QUrl.ComponentFormattingOption.FullyEncoded) in self._frame_links
                         or allows_demonstration_link(url)))
        self._demo_link_handler = DemonstrationLinkHandler(
            settings_manager,
            self._show_demo_link_error,
            self.transcript_view,
        )
        self.transcript_view.content_link_activated.connect(self._demo_link_handler.open_url)
        self.transcript_view.content_link_activated.connect(self._open_frame_link)
        self.transcript_view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.transcript_view.setWordWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
        )
        self.transcript_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.composer_frame = ChatComposerFrame(chat_tab)
        self.task_edit = ChatComposer(self.composer_frame)
        self.transcript_view.bind_search_shortcut(self.task_edit)
        self.task_edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.task_edit.setWordWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
        )
        self.task_edit.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.composer_frame.setObjectName("agentWorkspaceComposer")
        self.composer_footer = ChatFooter(self.composer_frame, spacing=2)  # the access stays in sight in the panel
        self.composer_menu_button = ChatMenuButton(self.composer_frame)
        self.composer_menu_button.setObjectName("agentComposerTools")
        self.composer_menu = self.composer_menu_button.menu()
        self.composer_footer.add(self.composer_menu_button, leading=True)
        self.settings_button = ChatSettingsButton(self.composer_frame)
        self.composer_footer.add(self.settings_button, leading=True)
        self.send_btn = ChatSubmitButton(self.composer_frame)
        self.send_btn.bind_composer(self.task_edit)
        self.stop_btn = ChatSubmitButton(self.composer_frame)
        self.stop_btn.set_busy(True)
        self.stop_btn.hide()
        from llm.ui.role_model_selector import RoleLlmModelSelector

        self.llm_model_selector = RoleLlmModelSelector(
            self.composer_frame,
            role=role,
            settings_manager=settings_manager,
            empty_label=QCoreApplication.translate(
                "AgentWorkspaceWindow", "LLM отключена"
            ),
            disable_label=QCoreApplication.translate(
                "AgentWorkspaceWindow", "Без LLM"
            ),
            tooltip=QCoreApplication.translate(
                "AgentWorkspaceWindow", "Модель этого диалога"
            ),
            combo=ChatChoiceCombo(compact_model=True),
        )
        from .conversation_controls import ConversationControls
        self.conversation_controls = ConversationControls(settings_manager, self.composer_frame)
        # Who answers stays in sight longest: all other agents are reached from there.
        self.composer_footer.add(self.conversation_controls.backend, priority=4)
        self.composer_footer.add(self.conversation_controls.model, priority=2)
        self.composer_footer.add(self.llm_model_selector, priority=2, field=self.llm_model_selector.combo)
        self.composer_footer.add(self.stop_btn)
        self.composer_footer.add(self.send_btn)
        chat_layout.addWidget(self.transcript_view, 1)
        self.frame_attachment = AgentFrameAttachment(runtime, self.composer_frame, compact=True)
        self.frame_attachment.changed.connect(self._sync_attached)
        self.frame_attachment.setVisible(allow_frame_attachment)
        for action in (self.frame_attachment.capture_action, self.frame_attachment.sequence_action):
            action.setVisible(allow_frame_attachment)
            self.composer_menu.addAction(action)
        self.attach_action = self.composer_menu.addAction("")
        self.attach_action.setObjectName("agentAttachSelection")
        self.attach_action.setIcon(themed_icon("attach"))
        self.attach_action.setVisible(False)
        self.skills_action = self.composer_menu.addAction("")
        self.skills_action.setIcon(themed_icon("book"))
        self.composer_menu.addSeparator()
        self.composer_menu.addMenu(self.conversation_controls.options_menu)
        self.clear_input_action = self.composer_menu.addAction("")
        self.clear_input_action.setIcon(themed_icon("trash"))
        self.clear_input_action.setObjectName("agentClearDraft")
        self.clear_input_action.triggered.connect(self.task_edit.clear)
        self.composer_frame.content_layout.addWidget(self.frame_attachment)
        self.composer_frame.content_layout.addWidget(self.task_edit)
        self.task_mode_combo = TaskModeCombo(settings_manager, self.composer_frame)
        self.task_mode_combo.setVisible(allow_frame_attachment)
        self.composer_footer.add(self.task_mode_combo, leading=True, priority=3)
        self.composer_frame.content_layout.addWidget(self.composer_footer)
        self.model_access = ModelAccessWatch(settings_manager, chat_tab)
        chat_layout.addWidget(self.composer_frame)
        self.hints_button = QPushButton(chat_tab)
        self.hints_button.setObjectName("agentHintsLine")
        self.hints_button.setFlat(True)
        self.hints_button.hide()
        chat_layout.insertWidget(chat_layout.indexOf(self.composer_frame), self.hints_button, 0,
                                 Qt.AlignmentFlag.AlignLeft)
        self.continue_edits_btn = QPushButton(self)
        self.continue_edits_btn.setObjectName("agent_continue_user_edits")
        self.continue_edits_btn.hide()
        self.decisions = DecisionPanel(self.continue_edits_btn, chat_tab)
        self.chat_pages.addWidget(chat_tab)
        self.tabs.addTab(self.chat_pages, "")
        self._place_over_field(self.decisions)

        hints_tab = QWidget(self.tabs)
        hints_layout = QVBoxLayout(hints_tab)
        hints_layout.setContentsMargins(0, 0, 0, 0)
        hints_layout.setSpacing(8)
        hints_header = QHBoxLayout()
        self.hints_count_label = QLabel(hints_tab)
        self.hints_filter_edit = QLineEdit(hints_tab)
        self.hints_filter_clear_btn = QPushButton(hints_tab)
        self.hints_refresh_btn = QPushButton(hints_tab)
        self.hints_clear_btn = QPushButton(hints_tab)
        self.hints_digest_label = QLabel(hints_tab)
        self.hints_digest_label.setWordWrap(True)
        self.hints_digest_label.setText(
            QCoreApplication.translate(
                "AgentWorkspaceWindow", "Сводка подсказок: нет"
            )
        )
        hints_layout.addWidget(self.hints_count_label)
        hints_header.addWidget(self.hints_filter_edit, 1)
        hints_header.addWidget(self.hints_filter_clear_btn)
        hints_header.addWidget(self.hints_refresh_btn)
        hints_header.addWidget(self.hints_clear_btn)
        self.hints_scroll = QScrollArea(hints_tab)
        self.hints_scroll.setWidgetResizable(True)
        self.hints_list = AgentHintList(self.hints_scroll)
        self.hints_scroll.setWidget(self.hints_list)
        hints_layout.addLayout(hints_header)
        hints_layout.addWidget(self.hints_digest_label)
        hints_layout.addWidget(self.hints_scroll, 1)
        self.tabs.addTab(hints_tab, "")
        self.hints_button.clicked.connect(lambda: self.tabs.setCurrentWidget(hints_tab))

        self.actions_scroll = QScrollArea(self.tabs)
        self.actions_scroll.setWidgetResizable(True)
        self.actions_list = AgentActionRecordList(self.actions_scroll)
        self.actions_scroll.setWidget(self.actions_list)
        self.tabs.addTab(self.actions_scroll, "")

        self.timeline_view = QTextBrowser(self.tabs)
        self._timeline_links = {}
        self.timeline_view.setOpenLinks(False)
        self.timeline_view.setOpenExternalLinks(False)
        self.timeline_view.anchorClicked.connect(self._open_timeline_link)
        self.tabs.addTab(self.timeline_view, "")

        self.context_view = QPlainTextEdit(self.tabs)
        self.context_view.setReadOnly(True)
        self.tabs.addTab(self.context_view, "")

        self.artifacts_view = QPlainTextEdit(self.tabs)
        self.artifacts_view.setReadOnly(True)
        self.tabs.addTab(self.artifacts_view, "")

        from ai_agent.settings_tab import AIAgentSettingsTab

        self.settings_view = AIAgentSettingsTab(
            settings_manager,
            self.tabs,
        )
        self.settings_view.permissions.permission_changed.connect(self.task_mode_combo.refresh_permissions)
        self.tabs.addTab(self.settings_view, "")

        self.details_button = WorkspacePageMenu(
            self.tabs,
            ((hints_tab, "bell"), (self.settings_view, "sliders")),
            (self.context_chips_label,), self,
            journal=(self.actions_scroll, self.timeline_view, self.context_view, self.artifacts_view),
        )
        header.addWidget(self.details_button)
        self._task_kind_caption = self.details_button.add_caption(self.task_kind_label)
        self._codex_caption = self.details_button.add_caption(self.codex_desktop_btn)
        self._reopen_caption = self.details_button.add_caption(self.reopen_codex_btn)
        self._usage_caption = self.details_button.add_caption(self.usage_button)
        self._compact_caption = self.details_button.add_caption(self.compact_chat_btn)
        self.offer_compact(False)
        self.review_button = QPushButton(self)
        self.review_button.hide()
        self.review_button.clicked.connect(lambda: self.region_review().start())
        self._review_caption = self.details_button.add_caption(self.review_button)
        self._review_caption.setVisible(False)
        self._sync_header()
        self.history_panel.folded.connect(self._sync_column)
        self.support_button = QPushButton(self)
        self.support_button.hide()
        self.support_button.clicked.connect(self.history_panel.support.show)
        self.details_button.add_caption(self.support_button)

        self.status_label = StatusLine(self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.actions_scroll.setObjectName("agent_workspace_actions_scroll")
        self.artifacts_view.setObjectName("agent_workspace_artifacts_view")
        self.context_chips_label.setObjectName(
            "agent_workspace_context_chips_label"
        )
        self.context_view.setObjectName("agent_workspace_context_view")
        self.hints_clear_btn.setObjectName("agent_workspace_hints_clear_btn")
        self.hints_count_label.setObjectName("agent_workspace_hints_count_label")
        self.hints_digest_label.setObjectName("agent_workspace_hints_digest_label")
        self.hints_filter_clear_btn.setObjectName(
            "agent_workspace_hints_filter_clear_btn"
        )
        self.hints_filter_edit.setObjectName("agent_workspace_hints_filter_edit")
        self.hints_refresh_btn.setObjectName("agent_workspace_hints_refresh_btn")
        self.hints_scroll.setObjectName("agent_workspace_hints_scroll")
        self.send_btn.setObjectName("agent_workspace_send_btn")
        self.stop_btn.setObjectName("agent_workspace_stop_btn")
        self.status_label.setObjectName("agent_workspace_status_label")
        self.tabs.setObjectName("agent_workspace_tabs")
        self.task_edit.setObjectName("agent_workspace_task_edit")
        self.timeline_view.setObjectName("agent_workspace_timeline_view")
        self.title_label.setObjectName("agent_workspace_title_label")
        self.transcript_view.setObjectName("agent_workspace_transcript_view")
        self.usage_button.setAccessibleName(
            "agent_workspace_usage_button"
        )

    def add_dialogues(self, dialogues) -> None:
        """``AgentList`` in the left column; its button stops everyone while the column is open."""
        self.history_panel.add_list(dialogues)
        self.history_panel.folded.connect(self._sync_stop)
        dialogues.someone_works.connect(self._sync_stop)
        dialogues.dialogue_opened.connect(self.leave_column)
        self._sync_stop()

    def add_agent_tabs(self, tabs) -> None:
        """``AgentTabs`` over the header: they go away together with the dialogue when the column takes its place."""
        self._content.layout().insertWidget(0, tabs)

    def _sync_stop(self, *_args) -> None:
        column = self.history_panel
        self.stop_all_button.set_needed(column.list.agents_work and (column.is_folded() or column.isHidden()))

    def showEvent(self, event):
        super().showEvent(event)
        # Once the splitter has a real width, the history can have its requested share of it.
        if not self._placed_columns:
            self._placed_columns = True
            if not self._narrow and not self.history_panel.is_folded():
                self.history_splitter.setSizes(self._window_columns)

    def keep_columns(self) -> None:
        """The widths in the window, before a panel squeezes them."""
        if not self._narrow and any(sizes := self.history_splitter.sizes()):
            self._window_columns = sizes

    def set_place(self, *, docked: bool, movable: bool) -> None:
        """A tab of a panel is narrow: the column stands instead of the dialogue, captions go into the menu."""
        self.place_button.setVisible(movable)
        if docked != self._narrow:
            self._column_folded[self._narrow] = self.history_panel.is_folded()
            self._narrow = docked
            self.stop_all_button.set_narrow(docked)
            margin = 8 if docked else 12
            self._content.layout().setContentsMargins(margin, margin, margin, margin)
            self.history_splitter.setHandleWidth(0 if docked else -1)
            self.history_splitter.handle(1).setEnabled(not docked)
            self.history_panel.fold(self._column_folded[docked])
            self._sync_column()
            if not docked:
                self.history_splitter.setSizes(self._window_columns)
            self._sync_header()
        self._name_place()

    def _name_place(self) -> None:
        self.place_button.setIcon(themed_icon("external" if self._narrow else "panel_right"))
        self.place_button.set_label(
            QCoreApplication.translate("AgentWorkspaceWindow", "Открыть отдельным окном") if self._narrow
            else QCoreApplication.translate("AgentWorkspaceWindow", "Поставить в правую панель"))
        self.column_button.set_label(self.history_panel.toggle_button.text())

    def _sync_column(self, *_args) -> None:
        folded = self.history_panel.is_folded()
        self.history_panel.setVisible(not (self._narrow and folded))
        self._content.setVisible(folded or not self._narrow)
        self.column_button.setVisible(self._narrow)
        if self._narrow and folded:
            self.history_splitter.setSizes([0, 1])

    def leave_column(self, *_args) -> None:
        """In a panel the column stands instead of the dialogue which the person has just chosen."""
        if self._narrow:
            self.history_panel.fold(True)

    def show_dialogue(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.leave_column()

    def offer_compact(self, available: bool) -> None:
        self._compact_caption.setVisible(available)

    def show_region_review(self) -> None:
        """The way to what agents have made and changed, while nobody has looked at it."""
        review = self.region_review()
        waiting = len(review.waiting) if review is not None else 0
        self.review_button.setText(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Проверить сделанное агентом: {count}").format(count=waiting))
        self._review_caption.setVisible(bool(waiting))
        if self.connected_chat is not None:
            self.connected_chat.show_again()

    def _place_over_field(self, panel: QWidget) -> None:
        """Into the page on the screen, right above its field."""
        page, frame = ((self.connected_chat, self.connected_chat.frame) if self._connected_dialogue
                       else (self.composer_frame.parentWidget(), self.composer_frame))
        layout = page.layout()
        if layout.indexOf(panel) < 0:
            shown = not panel.isHidden()
            layout.insertWidget(layout.indexOf(frame), panel)
            panel.setVisible(shown)

    @property
    def shows_connected(self) -> bool:
        """The dialogue on the screen is that of a connected agent."""
        return self._connected_dialogue

    @property
    def field(self) -> ChatComposer:
        """Where the person writes to the agent whose dialogue is on the screen."""
        return self.connected_chat.field if self._connected_dialogue else self.task_edit

    def set_task_kind(self, task_kind: TaskKind | str) -> None:
        self._task_kind = TaskKind(task_kind)
        label = (QCoreApplication.translate("AgentWorkspaceWindow", "Код")
                 if self._task_kind is TaskKind.CODE else
                 QCoreApplication.translate("AgentWorkspaceWindow", "Основной интерфейс"))
        self.task_kind_label.setText(label)
        self.task_kind_label.setProperty("taskKind", self._task_kind.value)
        self.task_kind_label.setAccessibleName(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Тип задачи: {task}").format(task=label))
        self.task_kind_label.setToolTip(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Тип задачи определяет подбор навыков. Разрешения и модель сохраняют своих владельцев."))

    def draft_pending(self) -> bool:
        return bool(self.task_edit.toPlainText() or self.frame_attachment.frames
                    or self.attachments is not None and self.attachments.filled
                    or getattr(self.frame_attachment, "_sequence_loading", False)
                    or self.connected_chat is not None and self.connected_chat.draft_pending())

    def add_attachments(self, attachments: Any) -> None:
        """One set for the window: it stands in the field on the screen and goes to the agent seen there."""
        self.attachments = attachments
        self.attach_action.setVisible(True)
        attachments.said.connect(self.say)
        attachments.unsaid.connect(self.unsay)
        attachments.changed.connect(self._sync_attached)
        self._place_attachments()

    def set_attaching(self, enabled: bool) -> None:
        self.attach_action.setEnabled(enabled)
        if self.connected_chat is not None:
            self.connected_chat.attach_button.setEnabled(enabled)

    def _place_attachments(self) -> None:
        chat = self.connected_chat if self._connected_dialogue else None
        frame, field = (chat.frame, chat.field) if chat is not None else (self.composer_frame, self.task_edit)
        if self.attachments.parentWidget() is not frame:
            layout = frame.content_layout
            layout.insertWidget(layout.indexOf(field), self.attachments)
            self.attachments.show_filled()

    def _sync_attached(self, *_args) -> None:
        objects = self.attachments is not None and self.attachments.filled
        self.send_btn.set_has_attachment(objects or bool(self.frame_attachment.frames))
        if self.connected_chat is not None:
            self.connected_chat.send_button.set_has_attachment(objects)

    def offer_responders(self, open_menu) -> None:
        """``open_menu(anchor)`` shows everybody who can answer, see ``responder_choice``."""
        self._open_responders = self.conversation_controls.backend.open_menu = open_menu

    def say(self, text: str) -> None:
        """Beside the field on the screen."""
        if self._connected_dialogue:
            self.connected_chat.say(text)
        else:
            self.status_label.setText(text)

    def unsay(self, text: str) -> None:
        """Takes these words back wherever they still stand; anything said after them stays."""
        if self.connected_chat is not None and self.connected_chat.notice_label.text() == text:
            self.connected_chat.say("")
        if self.status_label.text() == text:
            self._rest_text = self._text_at_rest()
            self.status_label.setText(self._rest_text)

    def add_dictation(self, recorder: Any) -> None:
        """``recorder``: the ``UIManager`` of the Selector window this chat belongs to."""
        self._recorder = recorder
        self.dictation = MessageDictation(self.task_edit, recorder, self.composer_frame, send_button=self.send_btn)
        self.composer_footer.add(self.dictation.button, before=self.stop_btn)
        self.dictation.recording_changed.connect(self._sync_sending)
        self.dictation.refused.connect(self.status_label.setText)

    def show_connected_dialogue(self, conversation_id: str) -> None:
        """The messages and the field of a dialogue with a connected agent; "" is the page of the Screph agent."""
        if conversation_id:
            if self.connected_chat is None:
                from .connected_agent_chat import ConnectedAgentChat

                self.connected_chat = ConnectedAgentChat(self.chat_pages, recorder=self._recorder,
                                                         attachments=self.attachments)
                self.connected_chat.region_review = lambda: self.region_review()
                self.connected_chat.offered = self.decisions.offered
                self.chat_pages.addWidget(self.connected_chat)
                self.connected_chat.responder.open_menu = self._open_responders
                self.connected_chat.read.connect(self.connected_read)
                self.connected_chat.read.connect(self._sync_header)
                self.connected_chat.reconnect_requested.connect(self.reconnect_requested)
                self.connected_chat.attach_button.clicked.connect(self.attach_action.trigger)
                self.connected_chat.settings_button.clicked.connect(self.settings_button.click)
                self.connected_chat.field_changed.connect(self.field_changed)
                self.connected_chat.changed.connect(self.connected_changed)
                self.connected_chat.sent.connect(self.explanation_sent)
                self._sync_attached()
            self.connected_chat.show_conversation(conversation_id)
        if self._connected_dialogue == bool(conversation_id):
            return
        writes = self.field.hasFocus()
        self._connected_dialogue = bool(conversation_id)
        self.chat_pages.setCurrentIndex(int(self._connected_dialogue))
        if self.attachments is not None:
            self._place_attachments()
        self._place_over_field(self.decisions)
        if writes:
            self.field.setFocus()
        self._sync_header()
        self.compact_chat_btn.setEnabled(not self._connected_dialogue)

    def _sync_header(self) -> None:
        """What belongs to the Screph agent leaves the header of another agent's dialogue."""
        own = not self._connected_dialogue
        recipient = None if own else self.connected_chat.recipient
        self.title_label.setText(
            QCoreApplication.translate("AgentWorkspaceWindow", "Агент Screph") if own else
            " · ".join(dict.fromkeys((recipient.name, recipient.agent))) if recipient is not None else
            QCoreApplication.translate("AgentWorkspaceWindow", "Подключённый агент"))
        self.task_kind_label.setVisible(own and not self._narrow)
        self._task_kind_caption.setVisible(own and self._narrow)
        self.codex_desktop_btn.setVisible(own and not self._narrow)
        self._codex_caption.setVisible(own and self._narrow)
        self.usage_button.setVisible(own and not self._narrow)
        self._usage_caption.setVisible(own and self._narrow)
        self.set_external_reopen_available(self._external_reopen_available)
        self._sync_desktop_notice()

    def _sync_desktop_notice(self) -> None:
        self.desktop_notice.setVisible(self._external_surface and not self._connected_dialogue)

    @property
    def external_surface(self) -> bool:
        """New tasks go to an application of their own, for example Codex Desktop."""
        return self._external_surface

    def set_execution_surface(self, external: bool) -> None:
        self._external_surface = external
        self._sync_desktop_notice()
        enabled = self._chat_enabled and not external
        self.conversation_controls.set_editable(enabled)
        self.llm_model_selector.setEnabled(enabled)

    def set_external_reopen_available(self, available: bool) -> None:
        self._external_reopen_available = available
        self.reopen_codex_btn.setVisible(available and not self._connected_dialogue and not self._narrow)
        self._reopen_caption.setVisible(available and not self._connected_dialogue and self._narrow)
        self.reopen_codex_btn.setEnabled(available)

    def retranslate_ui(self) -> None:
        self.desktop_notice.setText(QCoreApplication.translate("AgentWorkspaceWindow",
            "В Codex Desktop выберите модель и отправляйте сообщения вручную. "
            "Агент вернёт результат через подключение Screph. Текст ответа автоматически не копируется. "
            "Если ответа здесь нет, попросите агента передать его или скопируйте вручную."))
        self.desktop_notice.setAccessibleName(QCoreApplication.translate("AgentWorkspaceWindow",
            "Ручная отправка и возврат результата из Codex Desktop"))
        reopen_label = QCoreApplication.translate("AgentWorkspaceWindow", "Снова открыть черновик")
        self.reopen_codex_btn.setText(reopen_label)
        self.reopen_codex_btn.setAccessibleName(reopen_label)
        self.reopen_codex_btn.setToolTip(QCoreApplication.translate("AgentWorkspaceWindow",
            "Повторить открытие той же задачи, например после доверия к папке в Codex. "
            "Откроется новый черновик без Send; подключение и задача Screph сохраняются. "
            "Если работа в Codex уже идёт, вернитесь в её чат вручную."))
        self.codex_desktop_btn.setText(
            QCoreApplication.translate("AgentWorkspaceWindow", "Вернуться в Screph") if self._external_surface
            else QCoreApplication.translate("AgentWorkspaceWindow", "Перейти в Codex"))
        self.codex_desktop_btn.setToolTip(QCoreApplication.translate("AgentWorkspaceWindow",
            "Вернуть этот диалог в Screph и отозвать подключение задачи.") if self._external_surface else
            QCoreApplication.translate("AgentWorkspaceWindow",
            "Открыть черновик этого диалога в Codex Desktop. Отправьте его в Codex. "
            "Выбор действует в этом диалоге. Для переписки с подключённым агентом выберите его в списке агентов."))
        self.history_panel.retranslate_ui()
        self._name_place()
        self.conversation_controls.retranslate_ui()
        self.frame_attachment.retranslate_ui()
        self.search_button.set_label(QCoreApplication.translate("AgentWorkspaceWindow", "Найти в диалоге"))
        tools_text = QCoreApplication.translate("AgentWorkspaceWindow", "Вложения и инструменты")
        self.composer_menu_button.set_label(tools_text)
        self.settings_button.set_problem(self.model_access.problem)
        self.attach_action.setText(QCoreApplication.translate("AgentWorkspaceWindow", "Приложить выделенное"))
        self.skills_action.setText(QCoreApplication.translate("AgentWorkspaceWindow", "Навыки"))
        self.clear_input_action.setText(QCoreApplication.translate("AgentWorkspaceWindow", "Очистить поле ввода"))
        self.compact_chat_btn.setText(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Компактный чат"))
        self.compact_chat_btn.setToolTip(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Освободить Selector и показывать ответ агента в компактном чате"))
        self.compact_chat_btn.setAccessibleName(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Открыть компактный чат агента"))
        self._sync_header()
        self.set_task_kind(self._task_kind)
        self.usage_button.setAccessibleName(
            QCoreApplication.translate("AgentWorkspaceWindow", "Статистика токенов диалога")
        )
        self._refresh_usage_button()
        self.task_edit.setPlaceholderText(
            QCoreApplication.translate(
                "AgentWorkspaceWindow", "Опишите запрос агенту"
            )
        )
        self.send_btn.retranslate_ui()
        self.stop_btn.retranslate_ui()
        self.task_mode_combo.retranslate_ui()
        self.continue_edits_btn.setText(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Продолжить с моими изменениями"))
        self.continue_edits_btn.setToolTip(QCoreApplication.translate(
            "AgentWorkspaceWindow", "Отменить неприменённое предложение, перечитать проект после ваших правок и продолжить ту же задачу."))
        self.llm_model_selector.combo.setToolTip(
            QCoreApplication.translate(
                "AgentWorkspaceWindow", "Модель этого диалога"
            )
        )
        self.llm_model_selector.combo.setAccessibleName(
            QCoreApplication.translate("AgentWorkspaceWindow", "Модель этого диалога"))
        self.tabs.setTabText(
            0, QCoreApplication.translate("AgentWorkspaceWindow", "Чат")
        )
        self._name_hints_tab()
        self.tabs.setTabText(
            2, QCoreApplication.translate("AgentWorkspaceWindow", "Действия")
        )
        for page, title in (
            (self.timeline_view, QCoreApplication.translate("AgentWorkspaceWindow", "Хронология")),
            (self.context_view, QCoreApplication.translate("AgentWorkspaceWindow", "Контекст")),
            (self.artifacts_view, QCoreApplication.translate("AgentWorkspaceWindow", "Артефакты")),
            (self.settings_view, QCoreApplication.translate("AgentWorkspaceWindow", "Настройки")),
        ):
            self.tabs.setTabText(self.tabs.indexOf(page), title)
        self.support_button.setText(QCoreApplication.translate("AgentWorkspaceWindow", "Сведения для поддержки…"))
        self.details_button.retranslate_ui()
        self.hints_filter_edit.setPlaceholderText(
            QCoreApplication.translate(
                "AgentWorkspaceWindow", "Фильтр: source, event, action"
            )
        )
        set_compact_icon(self.hints_filter_clear_btn, QCoreApplication.translate("AgentWorkspaceWindow", "Сбросить фильтр подсказок"), glyph="filter-clear")
        set_compact_icon(self.hints_refresh_btn, QCoreApplication.translate("AgentWorkspaceWindow", "Обновить подсказки"), glyph="refresh")
        set_compact_icon(self.hints_clear_btn, QCoreApplication.translate("AgentWorkspaceWindow", "Очистить список ожидающих подсказок"), glyph="clear")
        self.hints_list.retranslate_ui()
        self.actions_list.retranslate_ui()
        self._rest_text = self._text_at_rest()
        self.status_label.setText(self._rest_text)
        self.llm_model_selector.refresh()
        self.set_messages(self._transcript_source_messages)

    def _open_chat_search(self):
        self.tabs.setCurrentIndex(0)
        (self.connected_chat.transcript if self._connected_dialogue else self.transcript_view).open_search()

    def set_usage(self, payload: Mapping[str, Any] | None) -> None:
        self._usage_snapshot = UsageSnapshot.from_payload(payload)
        self._refresh_usage_button()

    def _refresh_usage_button(self) -> None:
        snapshot = getattr(self, "_usage_snapshot", UsageSnapshot())
        counter = snapshot.counter_text(self.tr("Токены диалога"))
        self.usage_button.set_label(
            QCoreApplication.translate("AgentWorkspaceWindow", "Статистика токенов диалога"),
            tooltip=counter + "\n" + self.tr("Открыть подробную статистику текущего диалога"),
        )
        self.usage_button.setAccessibleDescription(counter)

    def usage_snapshot(self) -> UsageSnapshot:
        return getattr(self, "_usage_snapshot", UsageSnapshot())

    def set_hints_count(self, count: int, *, total: int | None = None) -> None:
        visible_count = max(0, int(count))
        self._hints_total = max(visible_count, int(total or 0))
        self._name_hints_tab()
        if total is None or int(total) == visible_count:
            self.hints_count_label.setText(
                QCoreApplication.translate(
                    "AgentWorkspaceWindow", "Ожидающие подсказки: {count}"
                ).format(count=visible_count)
            )
            return
        self.hints_count_label.setText(
            QCoreApplication.translate(
                "AgentWorkspaceWindow", "Ожидающие подсказки: {shown}/{total}"
            ).format(
                shown=visible_count,
                total=max(0, int(total)),
            )
        )

    def _name_hints_tab(self) -> None:
        name = QCoreApplication.translate("AgentWorkspaceWindow", "Подсказки")
        self.tabs.setTabText(1, f"{name} ({self._hints_total})" if self._hints_total else name)
        self.hints_button.setText(f"{name}: {self._hints_total}")
        self.hints_button.setVisible(bool(self._hints_total))

    def set_hints_digest(self, digest: Mapping[str, Any]) -> None:
        total = int(digest.get("total") or 0) if digest else 0
        if total <= 0:
            self.hints_digest_label.setText(
                QCoreApplication.translate(
                    "AgentWorkspaceWindow", "Сводка подсказок: нет"
                )
            )
            return
        categories = digest.get("categories") if isinstance(digest, dict) else {}
        category_text = _format_count_map(
            categories if isinstance(categories, dict) else {}
        )
        repeated_count = int(digest.get("repeated_count") or 0)
        escalated_count = int(digest.get("escalated_count") or 0)
        max_priority = int(digest.get("max_priority") or 0)
        self.hints_digest_label.setText(
            QCoreApplication.translate(
                "AgentWorkspaceWindow",
                "Сводка подсказок: категории {categories}; max priority={priority}; повторов={repeated}; повышено={escalated}",
            ).format(
                categories=category_text
                or QCoreApplication.translate("AgentWorkspaceWindow", "нет"),
                priority=max_priority,
                repeated=repeated_count,
                escalated=escalated_count,
            )
        )

    @property
    def messages(self) -> dict[str, Mapping[str, Any]]:
        """The rows behind the transcript, by their ids."""
        return {row["id"]: row for row in self._transcript_source_messages if row.get("id")}

    def set_messages(self, messages: Sequence[Mapping[str, Any]]) -> None:
        self._transcript_source_messages = list(messages)
        self._frame_links = {frame_url(frame): frame for message in messages
                             for frame in (message.get("metadata") or {}).get("history_frames", ())
                             if frame_url(frame)}
        self.transcript_view.set_messages(
            self.mark_messages(transcript_messages(self._transcript_source_messages)),
            streaming=any(isinstance(message, Mapping) and message.get("kind") == "stream"
                          for message in self._transcript_source_messages),
        )

    def _show_demo_link_error(self, message: str) -> None:
        self.status_label.setText(message)

    def _open_frame_link(self, url):
        frame = self._frame_links.get(url.toString(QUrl.ComponentFormattingOption.FullyEncoded))
        if frame is not None:
            self.frame_requested.emit(frame)

    def set_artifacts(self, records: Sequence[Mapping[str, Any]]) -> None:
        text = "\n\n".join(_compact_attachment_record(record) for record in records)
        self.artifacts_view.setPlainText(
            text
            or QCoreApplication.translate(
                "AgentWorkspaceWindow",
                "Вложения и артефакты появятся здесь после действий агента.",
            )
        )

    def set_context(self, payload: Mapping[str, Any]) -> None:
        self.context_view.setPlainText(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        )

    def set_timeline(
        self,
        events: Sequence[Mapping[str, Any]],
        action_rows: Sequence[Mapping[str, Any]],
    ) -> None:
        self.show_timeline(*render_history_timeline(events, action_rows))

    def show_timeline(self, html, links):
        self._timeline_links = links
        scroll = self.timeline_view.verticalScrollBar()
        position = scroll.value()
        following = position == scroll.maximum()
        self.timeline_view.setHtml(html)
        scroll.setValue(scroll.maximum() if following else position)

    def _open_timeline_link(self, url):
        link = self._timeline_links.get(url.toString(QUrl.ComponentFormattingOption.FullyEncoded))
        if link is None:
            return
        if url.scheme() == "object":
            open_link(f"object:{link['number']}", parent=self.timeline_view, report=self.status_label.setText,
                      objects=(link,))
        else:
            self.frame_requested.emit(link)

    def _text_at_rest(self) -> str:
        if self.model_access.access.state == UNCHECKED:
            return QCoreApplication.translate("AgentWorkspaceWindow", "Проверяю вход в ChatGPT и модели…")
        return ""

    def show_model_access(self, binding: Mapping[str, Any], *, role: str, applies: bool) -> None:
        self.model_access.follow(binding, role=role, applies=applies)
        self.conversation_controls.render(binding, self.model_access.access)
        self.settings_button.set_problem(self.model_access.problem)
        if self.status_label.text() == self._rest_text:
            self._rest_text = self._text_at_rest()
            self.status_label.setText(self._rest_text)

    def _sync_sending(self) -> None:
        """A message is sent whole: not while its words are still being dictated."""
        ready = self.task_edit.isEnabled() and not (self.dictation is not None and self.dictation.recording)
        self.task_edit.set_submit_enabled(ready)
        self.send_btn.set_available(ready)

    def set_chat_input_enabled(self, enabled: bool, *, can_stop: bool) -> None:
        """``enabled``: a new request may begin, and the settings of requests may change."""
        self._chat_enabled = bool(enabled)
        writes = enabled or self.takes_messages()
        self.codex_desktop_btn.setEnabled(enabled)
        self.history_panel.set_busy(not enabled)
        self.conversation_controls.set_editable(enabled and not self._external_surface)
        self.llm_model_selector.setEnabled(enabled and not self._external_surface)
        self.task_edit.setEnabled(writes)
        self.stop_btn.setVisible(can_stop)
        self.stop_btn.set_available(True)
        self._sync_sending()
        self.clear_input_action.setEnabled(writes)
        self.task_mode_combo.setEnabled(enabled and not can_stop)
        self.task_mode_combo.refresh_permissions()
    usage_requested = Signal()
