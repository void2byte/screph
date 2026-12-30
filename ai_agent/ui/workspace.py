"""Dedicated agent workspace window."""

from __future__ import annotations

from ui_common import notifications
from ui_common.agent_dialogs import mark_human_only
from ui_common.context_picker.composite import mark_writes_about_work
from ui_common.application_shutdown import application_shutdown_barrier

from datetime import datetime, timezone
import logging
import re
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from typing import Any, Mapping, Sequence

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from shiboken6 import isValid

from application_plugins.window_kinds import mark_window
from ai_agent.chat import AgentArtifactConsentState, AgentChatResult, AgentInvocationContext, AgentWorkspaceStore, AgentWorkspaceState, AgentWorkspaceStateError, AgentWorkspaceStateStore, build_workspace_chat_request, compact_chat_request, inspect_workspace_artifact_consent, proposed_actions_from_chat_result, resolve_agent_role, write_workspace_session_summary
from ai_agent.chat.workspace_state import WORKSPACE_TAB_IDS
from ai_agent.chat.session_storage import is_archived, mark_opened
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.chat.usage import AgentUsageAccumulator
from ai_agent.ui.changed_objects import KEY as CHANGED_OBJECTS, changed_objects
from ai_agent.ui.chat_execution import AgentChatExecution
from ai_agent.ui.delegated_execution import DelegatedTaskExecution
from ai_agent.chat.task_grant import TASK_MODES
from ai_agent.ui.queued_messages import QueuedMessages
from ai_agent.ui.task_interaction import AgentTaskInteraction
from ai_agent.ui.workspace_views import AgentWorkspaceViews
from llm.ui.usage import UsageDetailsDialog
from ai_agent.codegen_requests import CODEGEN_ACTION_REQUEST_EVENT
from ai_agent.history import AgentHistoryStore
from ai_agent.contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionStatus, AgentContextSnapshot, ProposedAction
from ai_agent.conversations.coordination import LiveDialogue, conversation_coordinator
from ai_agent.conversations.message_queue import FAILED, INTERRUPTED
from ai_agent.conversations.roi_sessions import with_connected_agent
from ai_agent.conversations.service import ConversationProject, MessageImage, conversation_service
from ai_agent.external.activity import client_title, external_agent_activity
from ai_agent.external.task_conversation import TaskConversation
from ai_agent.conversations.subject import (
    concerns_canvas, follows_selection, of_open_project, refresh_subject, same_subject, saved_subject,
    selection_context, settle_subject,
)
from ai_agent.settings_access import agent_refusal, agent_refusal_text
from ai_agent.ui.action_card import (
    action_record_edit_task,
)
from runtime.agent_hosts.chats import CODEX
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop
from settings_core.requirements import require_settings_manager
from ui_common.agent_ui_hooks import chat_attachments
from ui_common.agents_stop import AgentsStoppedRow, agents_stop_port, watch_stop_keys
from ui_common.application_surfaces import bring_forward

from .hint_inbox import (
    _chat_task_from_hint,
    _context_from_runtime_hint,
    _filter_hints_for_query,
    _hint_digest_from_hints,
    _hint_history_metadata,
    _sort_hints_for_display,
)
from .agent_messages import MessageRecipient, agent_messages
from .agent_places import observe_agent_turn
from .agent_roster import agent_roster
from .screph_dialogues import open_agent_settings
from .history_frames import action_frame, open_history_frame, placed_history_frame, turn_frames
from .workspace_records import (
    _action_decision_title,
    _action_record_summary_from_payload,
    _action_request_from_record,
    _action_request_payload,
    _action_result_answer,
    _action_spec_for_kind,
    _action_title,
    _approval_summary,
    _artifact_ref_dialog_line,
    _chat_result_status_text,
    _chat_turn_title,
    _compact_chat_result_payload,
    _compact_context_snapshot,
    _mapping,
    _mark_preview_required_after_restart,
    _opaque_token_digest,
    _policy_payload,
    _process_artifact_refs_from_chat_result,
    _proposed_action_disabled_policy_gate,
    _proposed_action_payload,
    _proposed_action_requires_confirmation,
    _record_has_preview_token_digest,
    _record_requires_repreview,
    _revert_token_from_record,
    _revert_token_from_result,
    _stored_action_request_payload,
    _workspace_session_context,
)

logger = logging.getLogger(__name__)
HINT_INBOX_TTL_SECONDS = 24 * 60 * 60
HOUR_MS = 60 * 60 * 1000


class AgentWorkspaceWindow(QWidget):
    """Full agent workspace shell with chat, timeline, and context panes."""

    task_submitted = Signal(str)
    conversation_changed = Signal(str)
    controlled_lifecycle_changed = Signal()
    # See ``_one_history_publication``.
    _processing_history_read_only = False
    connected_dialogue = ""  # its number when a connected agent leads the dialogue on screen
    is_general = True  # the others know one subject: a frame, a training or a calibration
    takes_own_picture = False  # every request takes a new picture of the same object, not the one of the field
    # A task which a connected agent has opened, see ``start_controlled_task``.
    _controlled_attached = False
    _controlled_execution = ""
    _controlled_conversation: TaskConversation | None = None
    _history_scope_depth = 0
    _history_scope_pending: frozenset[str] = frozenset()

    def __init__(
        self,
        *,
        runtime: Any,
        context: AgentContextSnapshot | None = None,
        initial_task: str = "",
        store: AgentWorkspaceStore | None = None,
        state_store: AgentWorkspaceStateStore | None = None,
        application_control_owned: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        if runtime is None:
            raise ValueError("AgentWorkspaceWindow requires runtime")
        settings_manager = require_settings_manager(
            getattr(runtime, "settings_manager", None),
            owner="AgentWorkspaceWindow",
        )
        super().__init__(parent, Qt.WindowType.Window)
        self.owner = parent  # stays the same while the chat stands in a panel of this window
        self.runtime = runtime
        self._injected_settings_manager = settings_manager
        self._application_control_owned = bool(application_control_owned)
        from uuid import uuid4
        self._presentation_origin = uuid4().hex
        self.context = context
        self.state_store = state_store or AgentWorkspaceStateStore()
        restored_state, state_error = self._load_workspace_state()
        self._workspace_state_error = state_error
        self.store = store or self._store_from_workspace_state(restored_state)
        self._task_state = AgentTaskState()
        self._last_action = ("", None)  # what the present task does, and since when
        self._answered_at = self._failed_at = ""
        self._delegated_execution = DelegatedTaskExecution(self)
        self._task_interaction = AgentTaskInteraction(self)
        self._usage_accumulator = AgentUsageAccumulator()
        self._region_review = None
        self._chat_execution = AgentChatExecution(runtime, self)
        self._controlled_window_closed = False
        self._project_moves: list[tuple[ConversationProject, str, bool]] = []  # saves waiting for the end of a turn
        self._pending_log_pages = {}
        from runtime.qt_jobs import QtJobController
        self._continuation_history_job = QtJobController(self)
        self._continuation_history_job.finished.connect(self._receive_continuation_history)
        self._timeline_job = QtJobController(self)
        self._timeline_job.finished.connect(self._receive_timeline)
        self._timeline_dirty = False
        self._prepared_history = None
        self._chat_execution.drain_changed.connect(self.controlled_lifecycle_changed)
        self._chat_execution.progress.connect(self._on_chat_worker_progress)
        self._chat_execution.stream_delta.connect(self._on_chat_worker_stream_delta)
        self._chat_execution.usage_updated.connect(self._on_chat_worker_usage)
        self._chat_execution.result.connect(self._on_chat_worker_result)
        self._chat_execution.idle.connect(self._on_chat_worker_finished)
        self._chat_execution.external_changed.connect(self._sync_external_reopen)
        external_agent_activity().access_changed.connect(self._agent_access_changed)
        self._chat_execution.tool_observed.connect(self._record_mcp_tool)
        self._chat_execution.frame_read.connect(self._record_frame_read)
        self._place_observer = None
        self._responders = None  # the menu of everybody who can answer
        self._pending_chat_turns: dict[str, dict[str, Any]] = {}
        self._pending_stream_messages: dict[str, dict[str, Any]] = {}
        self._pending_preview_tokens: dict[str, tuple[str, str]] = {}
        self._hint_queue_listener_registered = False
        self.setObjectName("agent_workspace")
        # A host dialog can embed this view; its composer, reviews and answers stay the person's.
        mark_human_only(self)
        mark_writes_about_work(self)
        mark_window(self, "agent", settings_manager)
        self.resize(900, 640)
        self._init_ui()
        self.views.tabs.currentChanged.connect(self._show_pending_log_page)
        self.views.connected_changed.connect(self._refresh_action_cards)  # written by the window of the task
        self.views.region_review = lambda: getattr(self.owner, "agent_region_review", None)
        agent_roster().review_changed.connect(self._show_region_review)
        self.views.show_region_review()
        self.views.explanation_sent.connect(self._task_interaction.explanation_sent)
        self.views.decisions.explanation_cancelled.connect(self._task_interaction.stop_explaining)
        self.views.decisions.offered_changed.connect(self._show_region_review, Qt.ConnectionType.QueuedConnection)
        from .conversation_subject import ConversationSubjectLine

        self.subject_line = ConversationSubjectLine(self)
        self.views.composer_frame.content_layout.insertWidget(0, self.subject_line)
        from .action_presentation import AgentActionPresentationController
        from .compact_chat_controller import AgentCompactChatController

        self._action_presentation = AgentActionPresentationController(self)
        self._action_presentation.interrupted.connect(self._on_action_presentation_interrupted)
        self._compact_chat = AgentCompactChatController(self)
        self.views.compact_chat_btn.clicked.connect(self._compact_chat.compact_manually)
        self._compact_chat.context_changed()
        self._restore_active_tab(restored_state.active_tab)
        self._register_hint_queue_listener()
        self.store.ensure_session(self._session_metadata())
        mark_opened(self.store.sessions_root, self.store.session_id)
        self._hourly = QTimer(self)
        self._hourly.setInterval(HOUR_MS)
        self._hourly.timeout.connect(self._every_hour)
        self._hourly.start()
        self.show_history(read_only=(
            getattr(self.runtime, "roi_target", None) is None and
            self.store.load_session_metadata().get("category") == "image_processing"))
        from ..conversations.controller import ConversationController

        self.conversations = ConversationController(self)
        self._recover_pending_actions_after_restart()
        self._reload_from_store()
        self.set_invocation_context(self.dialogue_context(self.store, opened=context))
        if initial_task:
            self.set_initial_task(initial_task)
        self.retranslate_ui()
        self._readonly_processing_history()
        if self._workspace_state_error:
            self.views.status_label.setText(self._workspace_state_error)
        application_shutdown_barrier().watch_tasks(self, self.describe_active_shutdown_tasks)
        from .plugin_host import install_agent_plugins
        install_agent_plugins(self)
        from ..conversations.coordination import conversation_coordinator
        conversation_coordinator().register(self)
        conversation_coordinator().dialogues_changed.connect(self._show_decisions, Qt.ConnectionType.QueuedConnection)
        agents_stop_port().changed.connect(self._follow_general_stop)
        watch_stop_keys(self)
        from .agent_list import AgentList
        self.views.add_dialogues(AgentList(self, self._agent_settings_manager()))
        self.conversation_changed.connect(self.views.leave_column)
        self.conversations.refresh()
        from .subagents import SubagentsPanel
        self.subagents = SubagentsPanel(self)
        self.views.transcript_view.parentWidget().layout().insertWidget(0, self.subagents)
        self.agent_tabs = None
        if self.is_general:
            from .agent_tabs import AgentTabs

            self.agent_tabs = AgentTabs(self)
            self.views.add_agent_tabs(self.agent_tabs)
        if self.is_general and not initial_task:
            self.conversations.return_to_connected()

    def describe_active_shutdown_tasks(self) -> list[str]:
        tasks = []
        if self.is_chat_busy():
            tasks.append(self.tr("Запрос Агента выполняется; выход отменит запрос."))
        if self._delegated_execution.waiter.active:
            tasks.append(self.tr("Агент ожидает завершения делегированной операции; выход прервёт задачу."))
        return tasks

    def closeEvent(self, event) -> None:
        if self._application_control_owned and self.controlled_workspace_ready()["draft_pending"]:
            event.ignore()
            self.conversations.show_draft()
            self.views.status_label.setText(self.tr(
                "Черновик сохранён в этом окне. Перед закрытием отправьте его "
                "или очистите текст и вложения."))
            return
        from application_plugins.workspace_host import close_workspace_plugins
        if not close_workspace_plugins(self, event):
            return
        from ..conversations.coordination import conversation_coordinator
        conversation_coordinator().cancel_descendants(self)
        self.subagents.detach_views()
        self.skills_controller.close()
        self._compact_chat.dismiss(restore=False)
        self._delegated_execution.revoke("workspace_closed")
        self.conversations.close()
        self.queued_messages.leave()
        self._task_state.cancel()
        self._continuation_history_job.cancel()
        self._chat_execution.cancel()
        self._persist_task_state(refresh_view=False)
        self.views.frame_attachment.clear()
        self._discard_all_pending_preview_tokens()
        router = getattr(self.runtime, "action_router", None)
        presentation = getattr(router, "adapters", {}).get("workspace_presentation")
        if presentation is not None:
            presentation.release_overlays(origin=self._presentation_origin)
        self._release_project_map()
        self._save_workspace_state()
        self._unregister_hint_queue_listener()
        super().closeEvent(event)
        if event.isAccepted():
            self._controlled_window_closed = True
            self.controlled_lifecycle_changed.emit()
            if self.chat_tab is not None:
                QTimer.singleShot(0, self.chat_tab, self.chat_tab.follow)

    # -- the place: a window of its own or the tab of the Selector

    @property
    def chat_tab(self):
        """The ``SelectorChatTab`` that can take this window, for the window «Агенты» of a Selector only."""
        tab = getattr(self.owner, "agent_chat_tab", None)
        return tab if tab is not None and tab.workspace is self else None

    @property
    def docked(self) -> bool:
        return self.chat_tab is not None and self.chat_tab.holds_chat()

    @property
    def compact(self) -> bool:
        return self._compact_chat.compact

    def is_open(self) -> bool:
        """The dialogue is before the person: on the screen, compact, or in the panel behind another tab."""
        return self.isVisible() or self.compact or self.docked and self.owner.isVisible()

    def on_screen(self) -> bool:
        """The person can see the dialogue itself now."""
        return self.isVisible() and not self.window().isMinimized() and (not self.docked or self.chat_tab.on_screen())

    def bring_to_person(self, *, activate: bool = True) -> None:
        """The only way to show the chat: in the tab if the person sees it, otherwise as a window."""
        if self.docked and not activate and self._compact_chat.put_away():
            self.chat_tab.come_with_program()
            return
        if self.chat_tab is not None:
            self.chat_tab.settle()
        if activate:
            bring_forward(self)
            return
        previous = self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.show()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, previous)

    def focus_field(self) -> None:
        self.views.show_dialogue()
        self.views.field.setFocus(Qt.FocusReason.OtherFocusReason)

    # -- the field: its agent and what is attached

    @property
    def recipient(self) -> MessageRecipient | None:
        """Who gets what is written in the field on the screen; None until that dialogue is read."""
        if self.views.shows_connected:
            return self.views.connected_chat.recipient
        return MessageRecipient("", "", QCoreApplication.translate("AgentMessages", "Агент Screph"), "", "", False,
                                own=True, takes_pictures=self.queued_messages.takes_pictures)

    def follow_field(self) -> None:
        """What is attached goes to the agent on the screen, and never with an earlier message being changed."""
        if self.attachments is None:
            return
        if self._field_of != self.conversations.shown:
            self._field_of = self.conversations.shown
            self.attachments.recall()
        editing = (self.views.connected_chat if self.views.shows_connected else self.queued_messages).editing
        self.attachments.set_aside(editing)
        self.views.set_attaching(not editing)
        recipient = self.recipient
        self.attachments.pictures.set_agent(*("",) if recipient is None else (
            recipient.agent, recipient.takes_pictures))

    def attach(self, references: Sequence[Mapping[str, Any]] | None = None) -> None:
        """Put objects into the field on the screen: those which a menu names, or what is selected."""
        if self.views.shows_connected:
            self.views.connected_chat.leave_edit()
        else:
            self.queued_messages.leave_edit(keep_text=True)
        self.attachments.attach(references)

    @contextmanager
    def moving(self):
        """The widget changes its place: a recording for its field goes on, whatever Qt hides meanwhile."""
        self._compact_chat.dismiss(restore=False)
        self.views.keep_columns()
        dictations = [chat.dictation for chat in (self.views, self.views.connected_chat)
                      if chat is not None and chat.dictation is not None]
        for dictation in dictations:
            dictation.moving = True
        try:
            yield
        finally:
            for dictation in dictations:
                dictation.moving = False
            self.follow_place()

    def follow_place(self) -> None:
        self.views.set_place(docked=self.docked, movable=self.chat_tab is not None)
        self._compact_chat.follow_owner()
        if self.agent_tabs is not None:
            self.agent_tabs.refresh()

    def _change_place(self) -> None:
        if self.docked:
            self.chat_tab.move_out()
        else:
            self.chat_tab.take_in()

    def showEvent(self, event) -> None:
        # Ordinary Agent close preserves this cached window and its draft. A
        # new showing gets a new lease; previously issued ports stay revoked.
        previous = getattr(self, "workspace_plugin_host", None)
        if previous is not None and previous.closed and previous._drained:
            from .plugin_host import install_agent_plugins
            install_agent_plugins(self)
            previous.deleteLater()
        super().showEvent(event)
        self.subject_line.refresh()
        self._show_pending_log_page()
        self.cleanup_line.check_soon()
        self.views.model_access.came_on_screen()

    def _every_hour(self) -> None:
        # An open dialogue stays off the archive even when nobody writes to it for months.
        mark_opened(self.store.sessions_root, self.store.session_id)
        self.cleanup_line.check()

    def _defer_log_page(self, widget, refresh):
        page = self.views.tabs.currentWidget()
        if self.connected_dialogue and (not self.isVisible() or self.window().isMinimized() or widget is not page):
            self._pending_log_pages[widget] = refresh
            return True
        self._pending_log_pages.pop(widget, None)
        return False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            self._show_pending_log_page()

    def _show_pending_log_page(self, *_):
        refresh = self._pending_log_pages.pop(self.views.tabs.currentWidget(), None)
        if refresh is not None:
            refresh()

    def _load_workspace_state(self) -> tuple[AgentWorkspaceState, str]:
        try:
            return self.state_store.load(), ""
        except AgentWorkspaceStateError as exc:
            logger.error("agent.workspace.state_restore_failed error=%s", exc)
            return AgentWorkspaceState(), str(exc)

    def _store_from_workspace_state(
        self,
        state: AgentWorkspaceState,
    ) -> AgentWorkspaceStore:
        session_id = str(state.selected_session_id or "").strip()
        if not session_id:
            return AgentWorkspaceStore()
        candidate = AgentWorkspaceStore(session_id=session_id)
        if candidate.paths.session_json.exists():
            # A global selection is never a route into an attached program.
            if candidate.load_session_metadata().get("surface") == "runtime_workbench":
                return AgentWorkspaceStore()
            from ..conversations.coordination import conversation_coordinator
            if conversation_coordinator().owner_window(session_id, candidate.sessions_root) is not None:
                return AgentWorkspaceStore()  # Another window has it open, and a dialogue has one owner.
            return candidate
        if is_archived(candidate.sessions_root, session_id):
            self._workspace_state_error = self.tr(
                "Последний диалог убран в архив. Он открывается щелчком в истории; сейчас создан новый.")
            return AgentWorkspaceStore()
        logger.error(
            "agent.workspace.selected_session_missing session_id=%s path=%s",
            session_id,
            candidate.paths.session_json,
        )
        self._workspace_state_error = self.tr(
            "Сохранённый диалог агента не найден; создан новый."
        )
        return AgentWorkspaceStore()

    def _restore_active_tab(self, active_tab: str) -> None:
        try:
            index = WORKSPACE_TAB_IDS.index(str(active_tab or "chat"))
        except ValueError:
            logger.error("agent.workspace.active_tab_invalid tab=%s", active_tab)
            index = 0
        self.views.tabs.setCurrentIndex(index)

    def _save_workspace_state(self) -> None:
        if self.history_read_only and not self.connected_dialogue:
            return  # The next start opens the window's own dialogue, which accepts requests.
        index = self.views.tabs.currentIndex()
        active_tab = WORKSPACE_TAB_IDS[index] if 0 <= index < len(WORKSPACE_TAB_IDS) else "chat"
        try:
            if self.history_read_only:
                state = replace(self.state_store.load(), connected_session_id=self.store.session_id)
            else:
                state = AgentWorkspaceState(selected_session_id=self.store.session_id)
            self.state_store.save(replace(state, active_tab=active_tab))
        except AgentWorkspaceStateError as exc:
            logger.error("agent.workspace.state_save_failed error=%s", exc)
            self.views.status_label.setText(str(exc))

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.views = AgentWorkspaceViews(
            runtime=self.runtime, settings_manager=self._agent_settings_manager(),
            role=self._llm_selector_role(),
            allow_frame_attachment=getattr(self.context, "competence", "") != "model_training",
            parent=self,
        )
        recorder = getattr(getattr(self.runtime, "selector_window", None), "ui_manager", None)
        if recorder is not None:
            self.views.add_dictation(recorder)
        self._field_of = ()  # the dialogue the field belongs to
        self.attachments = chat_attachments(self.owner, self.views) if self.is_general else None
        if self.attachments is not None:
            self.views.add_attachments(self.attachments)
            self.views.attach_action.triggered.connect(lambda: self.attach())
            self.views.field_changed.connect(self.follow_field)
        from .cleanup_line import CleanupLine
        self.cleanup_line = CleanupLine(self)
        layout.addWidget(self.cleanup_line)
        layout.addWidget(AgentsStoppedRow(self))
        layout.addWidget(self.views)
        from settings_modules.skills_browser_ports import skills_browser_ports
        from ui_common.agent_skills_controller import SkillChatController

        self.skills_controller = SkillChatController(
            self, self.views.task_edit, self._agent_settings_manager(),
            project_path_getter=lambda: self._context_payload().get("project_path", ""),
            backend_getter=lambda: self.views.conversation_controls.backend.currentData(),
            browser_ports=skills_browser_ports(),
            agent="assistant",
            task_kind_getter=lambda: self._skill_task_kind(),
        )
        self.views.skills_action.triggered.connect(self.skills_controller.open)
        self.views.conversation_controls.backend.currentIndexChanged.connect(self._sync_skill_button)
        self._sync_skill_button()
        self.queued_messages = QueuedMessages(self)
        self.views.stop_btn.stop_requested.connect(self.stop_by_person)
        self.views.send_btn.send_requested.connect(self.submit_task)
        self.views.llm_model_selector.selection_changed.connect(
            self._on_llm_model_selection_changed
        )
        self.views.hints_filter_edit.textChanged.connect(self._refresh_hints_view)
        self.views.hints_filter_clear_btn.clicked.connect(self._clear_hints_filter)
        self.views.hints_refresh_btn.clicked.connect(self._refresh_hints_view)
        self.views.hints_clear_btn.clicked.connect(self._clear_pending_hints)
        self.views.hints_list.accept_requested.connect(self._accept_hint)
        self.views.hints_list.chat_requested.connect(self._open_hint_in_chat)
        self.views.hints_list.dismiss_requested.connect(self._dismiss_hint)
        review = self._task_interaction.review_card
        for cards in (self.views.actions_list, self.views.decisions.cards):
            cards.apply_requested.connect(self._apply_action_record)
            cards.approve_requested.connect(lambda record: review(record, type(self)._approve_action_record))
            cards.reject_requested.connect(lambda record: review(record, type(self)._reject_action_record))
            cards.explain_requested.connect(self._task_interaction.explain)
            cards.revert_requested.connect(self._revert_action_record)
            cards.edit_requested.connect(self._edit_action_record)
            cards.inspect_requested.connect(lambda record: review(record, type(self)._inspect_region_record))
            cards.frame_requested.connect(self._open_history_frame)
        self.views.frame_requested.connect(self._open_history_frame)
        self.views.settings_view.settings_changed.connect(
            self._on_workspace_settings_changed
        )
        self.views.usage_requested.connect(self._show_usage_details)
        self.views.settings_button.clicked.connect(lambda: open_agent_settings())
        self.views.offer_responders(self.open_responders)
        self.views.reconnect_requested.connect(self._reconnect)
        self.views.connected_read.connect(lambda: self.conversations.name_connected())
        self.views.place_button.clicked.connect(self._change_place)
        self.views.codex_desktop_btn.clicked.connect(self.open_in_codex)
        self.views.reopen_codex_btn.clicked.connect(self.reopen_in_codex)
        self.views.continue_edits_btn.clicked.connect(self._task_interaction.continue_with_user_changes)

    def _sync_skill_button(self):
        enabled = self.views.conversation_controls.backend.currentData() in {"custom", "codex", "openhands"}
        self.views.skills_action.setEnabled(enabled)

    def open_responders(self, anchor, *, begin: bool = False) -> None:
        """Everybody who can answer here, under ``anchor``; ``begin``: with whom a new chat can start."""
        if self._responders is None:
            from .responder_choice import ResponderMenu

            self._responders = ResponderMenu(self)
        self._responders.open_at(anchor, begin=begin)

    def _reconnect(self, agent) -> None:
        from .chat_connector import chat_connector

        chat_connector().again(self, self._agent_settings_manager(), agent)

    def _open_history_frame(self, frame):
        self.views.status_label.setText(open_history_frame(self.runtime, frame))

    @Slot(str, object)
    def _record_frame_read(self, request_id, place):
        if self._place_observer is not None and request_id in self._pending_chat_turns:
            self._place_observer.publish(place)

    @Slot(str, object)
    def _record_mcp_tool(self, request_id, receipt):
        turn = self._pending_chat_turns.get(request_id)
        if turn is None or not self.connected_task:
            return
        image_id = receipt.get("image_id")
        frames = turn.get("history_frames", {})
        frame = frames.get(image_id) if image_id else None
        receipt = dict(receipt)
        placed = receipt.pop("placed_frame", None)
        at_turn_start = (not image_id and receipt["tool"].startswith("canvas.")
                         and receipt["status"] in {"applied", "preview", "completed"})
        if placed:
            frame = placed_history_frame(self.runtime, placed)
        elif at_turn_start:
            frame = frames.get("")
        delivered = [{"id": key, "frame": frames[key]} for key in receipt.get("image_ids", ()) if key in frames]
        self.store.append_timeline_event(kind="mcp_request", surface=self.context.source,
            competence=self.context.competence, metadata={**receipt, "request_id": request_id,
                **({"history_frame": frame, "frame_at_turn_start": at_turn_start} if frame else {}),
                **({"delivered_frames": delivered} if delivered else {})})
        self._refresh_timeline_view()

    def retranslate_ui(self) -> None:
        self.skills_controller.retranslate_ui()
        self.setWindowTitle(self.tr("Агенты") if self.is_general else self.tr("Агент"))
        from .execution_surface import selected_surface
        to_codex = selected_surface(self._agent_settings_manager(), conversation=self.store) == "codex_desktop"
        self.views.set_execution_surface(to_codex)
        self.views.retranslate_ui()
        if hasattr(self, "conversations"):
            self.conversations.show_models()
        self.queued_messages.retranslate_ui()
        self._compact_chat.retranslate_ui()
        if hasattr(self, "subagents"):
            self.subagents.retranslate_ui()
        self.subject_line.refresh()
        self._refresh_artifacts_view()
        self._refresh_settings_view()

    @Slot()
    def _show_usage_details(self) -> None:
        dialog = UsageDetailsDialog(
            self.views.usage_snapshot(),
            title=self.tr("Статистика токенов диалога"),
            parent=self,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.show()
        self._usage_dialog = dialog

    @Slot(object)
    def _on_chat_worker_usage(self, payload: dict) -> None:
        """Update the visible current turn without changing persisted history."""
        data = dict(payload or {})
        request_id = str(data.get("request_id") or "")
        if request_id not in self._pending_chat_turns:
            return
        usage = data.get("usage")
        if not isinstance(usage, Mapping):
            return
        self._usage_accumulator.observe(
            usage, request_id=request_id
        )
        self.views.set_usage(self._usage_accumulator.snapshot())

    def _subject_canvas(self, context: AgentContextSnapshot | None):
        """The Canvas whose objects this dialogue is about; other windows get their subject from their owner."""
        return getattr(self.runtime, "selector_canvas", None) if concerns_canvas(context) else None

    def dialogue_context(self, store=None, *, opened: AgentContextSnapshot | None = None):
        """The subject of a dialogue shown here: the object it is about, otherwise the current selection."""
        canvas = self._subject_canvas(opened or self.context)
        if canvas is None:
            return opened or self.context
        if opened is not None and not follows_selection(opened):
            return opened
        saved = saved_subject(store, canvas, origin=self._presentation_origin) if store is not None else None
        return saved or opened or selection_context(canvas)

    def has_live_task(self) -> bool:
        """The agent works, or its task waits for a person or a job."""
        return self._task_state.live or self._chat_execution.busy or self._delegated_execution.waiter.active

    def live_dialogue(self) -> LiveDialogue:
        """What the list of agents says about this window."""
        messages, phase = self.queued_messages, self._task_state.phase
        action, acted_at = self._last_action
        row = LiveDialogue(
            key=self.store.session_id, window=self, show=partial(show_agent_workspace, self), stop=self.stop_by_person,
            title=self.conversations.title if self.is_general else self.windowTitle(),
            payment=self.conversations.payment, answered_at=self._answered_at,
            failed_at=self._failed_at if phase == "failed" else "", conversation_id=self.connected_dialogue)
        if phase == "awaiting_confirmation" and not self._delegated_execution.applying:
            question = self._task_interaction.question
            return (replace(row, state="question", detail=question) if question else
                    replace(row, state="decision", detail=self._task_state.pending_title))
        if self.has_live_task():
            request = self._task_state.request
            return replace(row, state="working", detail=action or (request.text if request else ""), acted_at=acted_at)
        if messages.queue is not None and messages.queue.held:
            return replace(row, state="failed" if messages.queue.held in (FAILED, INTERRUPTED) else "stopped",
                           waiting=messages.queue.waiting, resume=messages.go_on)
        if messages.queue is None:
            return row
        hint, needs_model = messages.reads()
        return replace(row, hint=hint, needs_model=needs_model)

    def show_subagent(self, operation_id: str) -> None:
        show_agent_workspace(self)
        self.subagents.open_child(operation_id)

    def open_context(self, context: AgentContextSnapshot | None) -> bool:
        """Show the window to a person asking about ``context``; False when it keeps its present subject.

        Unfinished work belongs to the subject it was started with: its agent, its prepared
        changes and its confirmation survive any way of opening the window again.
        """
        if context is None:
            return True
        general = self._subject_canvas(context) is not None and follows_selection(context)
        if self.has_live_task():
            if general or same_subject(self.context, context):
                return True
            self.explain_unfinished_task()
            return False
        if general and self._subject_canvas(self.context) is not None and not follows_selection(self.context):
            # The object stays the subject; the history on screen follows the open project.
            context = refresh_subject(self.context, self._subject_canvas(context))
        self.set_invocation_context(context)
        return True

    def explain_unfinished_task(self) -> None:
        text = (self.tr("Агент ждёт вашего решения по прежнему вопросу, поэтому предмет разговора не изменён. "
                        "Примите решение или остановите задачу, затем спросите о другом.")
                if self._task_state.phase == "awaiting_confirmation" else
                self.tr("Агент ещё работает над прежним вопросом, поэтому предмет разговора не изменён. "
                        "Дождитесь ответа или остановите задачу, затем спросите о другом."))
        self.subject_line.explain(text)
        self.views.status_label.setText(text)

    def keep_for_later(self, text: str, *, repeat: bool = False) -> None:
        """Put a request that came while a task is unfinished into the input field instead of sending it."""
        self.set_initial_task(text, repeat=repeat)
        self.views.status_label.setText(
            self.tr("Запрос сохранён в поле ввода. Его можно отправить сейчас: работа агента не прервётся.")
            if self.queued_messages.available() else
            self.tr("Запрос сохранён в поле ввода. Агент ждёт вашего решения по прежнему вопросу: "
                    "примите его или остановите задачу, затем отправьте запрос.")
            if self._task_state.phase == "awaiting_confirmation" else
            self.tr("Запрос сохранён в поле ввода. Дождитесь текущего ответа и отправьте его."))

    def set_invocation_context(
        self,
        context: AgentContextSnapshot | None,
        *,
        _continuation: bool = False,
    ) -> None:
        normalized_context = _workspace_session_context(
            context,
            session_id=self.store.session_id,
        )
        canvas = self._subject_canvas(normalized_context)
        if canvas is not None:
            normalized_context = settle_subject(normalized_context, canvas)
        # The surfaces which give a context know what is selected, not who runs the task of this window.
        normalized_context = replace(normalized_context, metadata={**dict(normalized_context.metadata),
                                     "agent_workspace_origin": self._presentation_origin},
                                     connected_agent=getattr(self.context, "connected_agent", False),
                                     agent_name=getattr(self.context, "agent_name", ""))
        if _continuation and self.context == normalized_context:
            self._append_context_snapshot(reason="invocation_context")
            return
        if self.context != normalized_context:
            if self._chat_execution.external is not None and not _continuation:
                self._chat_execution.cancel()
            self._action_presentation.cancel()
            self._discard_all_pending_preview_tokens()
        previous_scope = self._compact_chat.context_scope(self.context)
        self.context = normalized_context
        self.views.set_task_kind(self._skill_task_kind())
        if previous_scope != self._compact_chat.context_scope(normalized_context):
            from ..conversations.coordination import conversation_coordinator
            conversation_coordinator().cancel_descendants(self)
            self._compact_chat.context_changed()
        if self.context.competence == "model_training":
            self.views.frame_attachment.clear()
        self.views.frame_attachment.setVisible(self.context.competence != "model_training")
        self.views.frame_attachment.capture_action.setVisible(self.context.competence != "model_training")
        self.views.frame_attachment.sequence_action.setVisible(self.context.competence != "model_training")
        self.views.task_mode_combo.setVisible(self.context.competence != "model_training")
        self.views.llm_model_selector.set_role(self._llm_selector_role())
        self.views.llm_model_selector.refresh()
        self.views.context_chips_label.setText(self._context_chips())
        self.subject_line.refresh()
        self._append_context_snapshot(reason="invocation_context")
        self._refresh_actions_view()
        self._refresh_context_view()
        self._refresh_history()

    def _skill_task_kind(self):
        from runtime.agent_skills import task_kind_for_competence
        return task_kind_for_competence(getattr(self.context, "competence", ""))

    def set_initial_task(self, text: str, *, repeat: bool = False) -> None:
        """Add a task to the unsent message; one already waiting there is added again only by ``repeat``."""
        task = str(text or "").strip()
        if not task:
            return
        self.conversations.show_own()
        if self.history_read_only:
            self.conversations.new(context=self.context)  # The task comes from outside, not for the history on screen.
        if repeat or f"\n{task}\n" not in f"\n{self.views.task_edit.toPlainText()}\n":
            self.views.task_edit.append_text(task)
        self.views.tabs.setCurrentIndex(0)
        self.views.task_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def submit_initial_task(self, text: str) -> None:
        """Send a task composed by the program without touching the draft; a refused task joins the draft."""
        self.conversations.show_own()
        if self.history_read_only:
            self.conversations.new(context=self.context)
        attached = self.views.frame_attachment
        pictures = attached.snapshot_draft()
        if pictures:
            attached.clear()  # They belong to the unsent message.
        try:
            sent = self.submit_task_text(text)
        finally:
            if pictures and not attached.frames:
                attached.restore_draft(pictures)
        if not sent:
            self.set_initial_task(text)

    def submit_task(self) -> None:
        if self.queued_messages.save_edit():
            return
        if self.attachments is None or not self.attachments.filled:
            if self.submit_task_text(self.views.task_edit.toPlainText()):
                self.views.explanation_sent.emit()
            return
        self.follow_field()  # the settings of the agent may have changed
        self.attachments.send(self._submit_with_objects)

    def _submit_with_objects(self, objects: Sequence[Mapping[str, Any]], images: Sequence[Mapping[str, Any]]) -> None:
        try:
            if self.submit_task_text(self.views.task_edit.toPlainText(), objects=objects,
                                     images=[MessageImage(**image) for image in images]):
                self.views.explanation_sent.emit()
        finally:
            self.attachments.kept()  # unless the dialogue has taken them

    def open_in_codex(self) -> None:
        """Transfer the current draft through a fresh, explicit application lease."""
        if self._chat_execution.busy:
            self.views.status_label.setText(self.tr("Остановите текущий запрос перед переходом в Codex."))
            return
        if self._readonly_processing_history():
            return
        from .execution_surface import select_surface, selected_surface
        settings = self._agent_settings_manager()
        try:
            if selected_surface(settings, conversation=self.store) == "codex_desktop":
                select_surface(settings, "embedded", conversation=self.store)
                self.stop_task()
                self.retranslate_ui()
                self.views.status_label.setText(self.tr("Новые задачи будут выполняться в Screph."))
                return
            if self.attachments is not None and self.attachments.filled:
                self._say_objects_stay()
                return
            select_surface(settings, "codex_desktop", conversation=self.store)
        except ValueError as exc:
            self.views.status_label.setText(str(exc))
            return
        self.retranslate_ui()
        text = self.views.task_edit.toPlainText()
        if text.strip() or self.views.frame_attachment.frames:
            self.submit_task_text(text, input_channel="external")
        else:
            self.views.status_label.setText(self.tr("Напишите задачу для Codex Desktop в этом диалоге."))
            self.views.task_edit.setFocus()

    def _say_objects_stay(self) -> None:
        self.views.status_label.setText(self.tr(
            "Сообщение не отправлено: в этом диалоге агент получает только текст и кадры. Уберите объекты."))

    def is_chat_busy(self) -> bool:
        return self._chat_execution.busy

    def conversation_navigation_locked(self) -> bool:
        """A controlled task retains its store until its terminal receipt drains."""
        return self._controlled_attached

    @property
    def connected_task(self) -> bool:
        """A task which a connected agent does itself is open here: Screph runs no model for it."""
        return self._controlled_attached and self._controlled_execution == "external"

    def controlled_workspace_ready(self) -> dict:
        drained = (self._chat_execution.drained and not self._delegated_execution.waiter.active
                   and not self._continuation_history_job.is_running
                   and not self._timeline_job.is_running
                   and not self._task_interaction.pending
                   and not (self.store.background_publication and self.store.background_publication.busy))
        return {"drained": drained, "draft_pending": self.views.draft_pending(),
                "window_visible": self.isVisible(), "window_closed": self._controlled_window_closed}

    def controlled_view_free(self, session_id: str) -> bool:
        """Whether a task in this dialogue may open here: nothing works, and the person keeps what they look at."""
        ready = self.controlled_workspace_ready()
        if (self._controlled_attached or self.is_chat_busy() or self._task_state.live
                or not ready["drained"] or ready["window_closed"]):
            return False
        return self.store.session_id == session_id or not (ready["window_visible"] or ready["draft_pending"])

    def _forget_controlled_task(self) -> None:
        for name in ("_controlled_execution", "_controlled_conversation", "_controlled_artifact_consent",
                     "_controlled_error", "_controlled_last_result", "_controlled_released",
                     "_controlled_coding_scope"):
            self.__dict__.pop(name, None)

    def _release_project_map(self) -> None:
        from ..adapters.canvas_project_map import CanvasMapAgentAdapter

        router = getattr(self.runtime, "action_router", None)
        project_map = getattr(router, "adapters", {}).get("canvas_project_map")
        if isinstance(project_map, CanvasMapAgentAdapter):
            project_map.release_overlays(origin=self._presentation_origin)

    def detach_controlled_task(self) -> None:
        """Release navigation only after the broker has saved the terminal receipt."""
        if not self.controlled_workspace_ready()["drained"]:
            raise ValueError("agent.control.task_draining")
        self._release_project_map()
        connected = self.connected_task
        self._controlled_attached = False
        self._forget_controlled_task()
        if connected:
            from ..conversations.coordination import conversation_coordinator

            if isinstance(getattr(self.runtime, "history_store", None), AgentHistoryStore):
                self.runtime.history_store.release_session_store(self.store)
            self.store.background_publication = None
            conversation_coordinator().window_switched(self, self.store.session_id)  # From now on it only reads.
            self.views.set_chat_input_enabled(True, can_stop=False)
            self.views.status_label.clear()
        self.conversations.refresh()

    def prepare_controlled_session(self, *, context, store, state_store) -> None:
        """Show the dialogue of the next task: a new one or that of a connected agent. See ``controlled_view_free``."""
        from ..conversations.store import ConversationStore

        self._forget_controlled_task()
        binding = ConversationStore(store)
        if not binding.path.exists():
            store.ensure_session(self._session_metadata(context))
            self.conversations._initialize_binding(binding, self.conversations.default_backend())
        self.state_store = state_store
        self.conversations._switch(store, context=context, created=True)
        if self.store is not store:
            raise ValueError("agent.control.workspace_unavailable")
        self._controlled_window_closed = False

    def close_controlled_view(self) -> bool:
        ready = self.controlled_workspace_ready()
        if not ready["drained"]:
            raise ValueError("agent.control.task_draining")
        if ready["draft_pending"]:
            raise ValueError("agent.control.workspace_draft_pending")
        self.close()
        return self._controlled_window_closed

    def start_controlled_task(self, objective: str, *, execution: str, mode: str, artifact_consent: bool,
                              output_root: str = "", code_scope=None,
                              conversation: TaskConversation | None = None) -> dict:
        """Admit an explicit local application-control task through ordinary owners.

        The control host supplies a dedicated workspace and store. Consent is
        scoped to this task and respects the current image settings.
        ``conversation``: the dialogue of the connected agent, which can stop the task and keeps what it has done.
        """
        if execution not in {"external", "embedded"} or mode not in TASK_MODES:
            raise ValueError("agent.control.invalid_execution")
        if not objective.strip() or self._task_state.task_id or self.is_chat_busy():
            raise ValueError("agent.control.task_unavailable")
        self._controlled_attached = True
        self._controlled_window_closed = False
        if code_scope is not None:
            from ide_interaction.agent_handoff_v2.coding_scope import CodingScope
            from screen_selector.selector.persistence.project_location import safe_project_path
            if not isinstance(code_scope, CodingScope) or not output_root:
                raise ValueError("agent.control.code_scope_invalid")
            code_scope.revalidate()
            if not code_scope.workspace.is_relative_to(safe_project_path(output_root)):
                raise ValueError("agent.control.code_scope_outside_output_root")
        # Consumed once by begin(); never reconstructed from persisted context.
        self._controlled_coding_scope = code_scope
        self._controlled_execution, self._controlled_conversation = execution, conversation
        if execution == "external":
            from ..chat.history_publication import BackgroundHistoryPublication
            from ..conversations.coordination import conversation_coordinator

            self.store.background_publication = BackgroundHistoryPublication(
                self.store.paths, self.controlled_lifecycle_changed.emit)
            if isinstance(getattr(self.runtime, "history_store", None), AgentHistoryStore):
                self.runtime.history_store.bind_session_store(self.store)
            conversation_coordinator().register(self)  # Until the task ends, only this window writes to the dialogue.
        self.retranslate_ui()
        self._controlled_artifact_consent = bool(artifact_consent)
        self._controlled_error = ""
        settings = self.runtime.settings_access.load()
        if code := agent_refusal(settings, replace(self.context, connected_agent=execution == "external")):
            self._task_state.phase = "blocked"
            self._controlled_error, self._controlled_released = code, True
            self.views.status_label.setText(agent_refusal_text(code))
            return self.controlled_task_status()
        if output_root:
            from pathlib import Path
            path = Path(output_root)
            if not path.is_absolute():
                raise ValueError("agent.control.output_root_absolute_required")
            self.context = replace(self.context, metadata={**dict(self.context.metadata),
                                   "delegated_output_root": str(path.resolve())})
        self.views.task_mode_combo.setCurrentIndex(self.views.task_mode_combo.findData(mode))
        if artifact_consent and getattr(self.runtime, "canvas_frame_attachment", None) is not None:
            from ai_agent.chat.artifact_consent import build_artifact_policy
            policy = build_artifact_policy(settings, artifact_consent_granted=True)
            if policy.allow_images and policy.default_payload_mode in {"text_with_images", "selected_full_context"}:
                self.views.frame_attachment.capture()
        try:
            self._submit_task(objective.strip(), input_channel="control")
        except Exception:
            logger.exception("agent.control.submit_failed")
            self._chat_execution.cancel()
            self._delegated_execution.revoke("control_admission_failed")
            self._task_state.phase = "blocked"
            self._controlled_error, self._controlled_released = "agent.control.admission_failed", True
        return self.controlled_task_status()

    def controlled_task_status(self) -> dict:
        """Public projection for the authenticated broker; no private Qt access."""
        state = self._task_state.snapshot()
        status = state.get("phase", "idle")
        error = getattr(self, "_controlled_error", "")
        if status == "awaiting_confirmation":
            status, error = "blocked", "agent.control.review_required"
        released = bool(getattr(self, "_controlled_released", False))
        if released and status not in {"completed", "failed", "blocked"}:
            status = "cancelled"
        result = {"status": status, "error_code": error, "session_id": self.store.session_id,
                  "task_id": self._task_state.task_id, "task": state,
                  "busy": self.is_chat_busy(), "control_released": released,
                  **self.controlled_workspace_ready(),
                  "history_ref": {"session_id": self.store.session_id,
                                  "sessions_root": str(self.store.sessions_root),
                                  "session_dir": str(self.store.paths.session_dir)}}
        from ..external.refusals import explanation, rejected_by_person
        result.update(explanation(error) | rejected_by_person(
            state, in_dialogue=self._controlled_conversation is not None))
        last_result = getattr(self, "_controlled_last_result", None)
        if last_result is not None:
            result["result"] = dict(last_result)
        external = self.controlled_session
        if external is not None:
            bundle = external.bundle
            result["connection"] = {"connection_id": bundle.connection_id,
                "descriptor": str(bundle.connection_path), "client": str(bundle.client_path),
                "workspace": str(bundle.workspace), "handoff": str(bundle.instructions_path)}
        return result

    @property
    def controlled_session(self):
        """The task's session with an external agent while its connection is open, else None."""
        external = self._chat_execution.external
        return external if (external is not None and external.bundle is not None
                            and not external.closed.is_set()) else None

    def request_controlled_stop(self) -> None:
        """Any thread: nothing of this task starts any more. ``cancel_controlled_task`` follows."""
        self._chat_execution.request_stop()
        grant = self._delegated_execution.grant
        if grant is not None:
            grant.revoke("stopped")

    def cancel_controlled_task(self) -> dict:
        self.stop_task()
        # A blocked domain task is already terminal; preserve its receipt and
        # failure phase while acknowledging explicit control-lease revocation.
        self._controlled_released = True
        self.controlled_lifecycle_changed.emit()
        return self.controlled_task_status()

    def retire_controlled_task(self) -> dict:
        """Revoke a terminal task without rewriting its completed/failed phase."""
        if self._task_state.phase not in {"completed", "failed", "cancelled", "blocked", "idle"}:
            raise ValueError("agent.control.task_active")
        if getattr(self, "_controlled_released", False):
            return self.controlled_task_status()
        self._delegated_execution.revoke("control_task_retired")
        self._chat_execution.cancel()
        self._discard_all_pending_preview_tokens()
        self._controlled_released = True
        self._persist_task_state()
        return self.controlled_task_status()

    @Slot()
    def _sync_external_reopen(self) -> None:
        self.views.set_external_reopen_available(
            self._task_state.live and self._chat_execution.external_reopen_available)

    @Slot()
    def reopen_in_codex(self) -> None:
        """Repeat the active handoff without changing its task or authority."""
        self._sync_external_reopen()
        if not self.views.reopen_codex_btn.isEnabled():
            return
        try:
            self._chat_execution.reopen_external()
        except Exception:
            logger.warning("agent.external_reopen_failed")
            self.views.status_label.setText(self.tr(
                "Не удалось повторно открыть Codex. Подключение к текущей задаче сохранено; попробуйте ещё раз."))
            self._sync_external_reopen()
            return
        self.views.status_label.setText(self.tr(
            "Переход в Codex повторён для текущей задачи. Проверьте черновик перед Send; если работа уже идёт, откройте её чат вручную."))

    @Slot()
    def stop_by_person(self) -> None:
        """The Stop button of this window and of the compact chat."""
        ordered_by = self._controlled_conversation
        if ordered_by is not None:  # Without its dialogue the connected agent would simply order the next task.
            agent_messages().stop(ordered_by.id)
        if not self.connected_task:  # That one ends as soon as its running change is finished.
            self.stop_task()

    @Slot()
    def _follow_general_stop(self) -> None:
        """All agents were stopped or may go on. A task of a connected agent is ended by its broker."""
        if general_stop().active() and self.has_live_task() and not self._controlled_attached:
            self.stop_task()
        self.queued_messages.settle(adopt_selection=True)

    @Slot()
    def _agent_access_changed(self) -> None:
        """The broker stops the tasks of connected agents; a turn handed over to Codex Desktop is known only here."""
        if (self._chat_execution.external is not None and not self.connected_task
                and not self.runtime.settings_access.connected_agents_enabled()):
            self.stop_task()
            self.views.status_label.setText(agent_refusal_text("agent.connected_agents_disabled"))

    @Slot()
    def stop_task(self) -> None:
        from ..conversations.coordination import conversation_coordinator
        conversation_coordinator().cancel_descendants(self)
        self._compact_chat.dismiss(restore=True)
        self._delegated_execution.revoke("stopped")
        self._task_state.cancel()
        self._continuation_history_job.cancel()
        self._chat_execution.cancel()
        self.queued_messages.stop()
        self._persist_task_state()
        self._discard_all_pending_preview_tokens()
        if self._chat_execution.busy:
            self.views.stop_btn.set_available(False)
        else:
            self.views.set_chat_input_enabled(True, can_stop=False)
        self.views.status_label.setText(self.tr("Остановка запроса…"))

    def submit_task_text(self, text: str, *, input_channel: str = "text",
                         objects: Sequence[Mapping[str, Any]] = (), images: Sequence[MessageImage] = ()) -> bool:
        """Start a request; False means that nothing was sent and the reason is on screen."""
        from screen_selector.selector.application.element_commands import ElementCommandError

        if self.connected_task and input_channel not in {"control", "continuation"}:
            self._say_connected_agent_leads()
            return False
        if self._readonly_processing_history():
            return False
        if (getattr(self, "_coordination_child_private", False)
                and input_channel not in {"coordination", "continuation"}):
            self.views.status_label.setText(self.tr("Поручите новую задачу субагенту из родительского чата."))
            return False

        text = str(text or "").strip()
        if (not text and not self.views.frame_attachment.frames and not objects
                and input_channel not in {"continuation", "queue"}):
            self.views.status_label.setText(self.tr("Введите запрос или прикрепите изображение."))
            return False
        # A delegated message is separate from the target user's unsent media.
        # Its ordinary admission may still ask for native-history image consent.
        draft_frames = self.views.frame_attachment.snapshot_draft() if input_channel == "coordination" else None
        if draft_frames is not None:
            self.views.frame_attachment.clear()
        try:
            accepted = self.queued_messages.accept(text, input_channel, objects=objects, images=images)
            if accepted is None and objects:
                self._say_objects_stay()
                return False
            return self._submit_task(text, input_channel=input_channel) if accepted is None else accepted
        except Exception as exc:
            if input_channel == "continuation" and self._chat_execution.external is not None:
                self._chat_execution.cancel()
            if isinstance(exc, ElementCommandError) and exc.code == "turn_stale":
                self._delegated_execution.revoke(exc.code)
                self._task_state.phase = "blocked"
                if getattr(self, "_controlled_execution", ""):
                    self._controlled_error = exc.code
                self._persist_task_state()
                self.views.status_label.setText(self.tr(
                    "Продолжение остановлено: проект изменился. Начните новую задачу."
                ))
                self._restore_chat_input_after_terminal_decision()
                logger.info("agent.workspace.continuation_stale code=%s", exc.code)
                return False
            controlled = getattr(self, "_controlled_execution", "")
            if input_channel == "continuation" and (controlled or self._task_state.runtime_session is not None):
                # A retired Workbench owner may already be hidden. A modal
                # error would stall its shutdown or an unattended client.
                logger.exception("agent.workspace.continuation_failed")
                code = str(exc)
                self._delegated_execution.revoke("continuation_failed")
                self._task_state.block_continuation()
                if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+", code):
                    code = "agent.control.continuation_failed"
                if controlled:
                    self._controlled_error = code
                self._persist_task_state()
                self.views.status_label.setText(self.tr(
                    "Продолжение задачи остановлено: {error}").format(error=code))
                self._restore_chat_input_after_terminal_decision()
                if controlled:
                    self.controlled_lifecycle_changed.emit()
                return False
            logger.exception("agent.workspace.submit_failed")
            self.queued_messages.not_started(text, input_channel)
            self._restore_failed_submission()
            self._persist_task_state()
            self.views.status_label.setText(str(exc))
            if input_channel == "queue":
                return False  # Nobody has pressed a button; the line above the field says that the messages wait.
            notifications.critical(
                self,
                self.tr("Ошибка агента"),
                self.tr("Не удалось обработать запрос агента: {error}").format(
                    error=exc
                ),
            )
            return False
        finally:
            if draft_frames is not None and not self.views.frame_attachment.frames:
                self.views.frame_attachment.restore_draft(draft_frames)

    def _submit_task(self, text: str, *, input_channel: str = "text") -> bool:
        if self._chat_execution.busy:
            self.views.status_label.setText(
                self.tr("Дождитесь завершения текущего запроса агенту.")
            )
            return False
        if general_stop().active():  # What the person writes in the chat waits in its queue instead.
            self.views.status_label.setText(agent_refusal_text(ALL_STOPPED))
            return False
        continuation = input_channel == "continuation"
        from .execution_surface import selected_surface
        external_submission = (getattr(self, "_controlled_execution", "") == "external" or (
            not continuation
            and not getattr(self, "_coordination_managed", False)
            and selected_surface(self._agent_settings_manager(), conversation=self.store) == "codex_desktop"
            and not getattr(self, "_controlled_execution", "")
        )) and not continuation
        # Every check, approval, answer and job of the task learns who runs it from this context.
        # A continuation goes to the open connection, and without one to Screph's own model.
        connected = external_submission or (continuation and self._chat_execution.external is not None)
        context = replace(self.context, connected_agent=connected,
                          agent_name=self._connected_name() if connected else "")
        if external_submission and (code := agent_refusal(self.runtime.settings_access.load(), context)):
            self.views.status_label.setText(agent_refusal_text(code))
            return
        self.context = context
        if not continuation and self._chat_execution.external is not None:
            self._chat_execution.cancel()
        refresh_context = getattr(self.runtime, "refresh_chat_context", None)
        if input_channel != "cv_quick" and callable(refresh_context):
            # A continuation belongs to the subject of its task and keeps it while the selection moves on.
            self.set_invocation_context(refresh_context(self.context, adopt_selection=not (
                continuation or self.queued_messages.follows_the_work)), _continuation=continuation)
        context_payload = self._context_payload()
        invocation_context = self._invocation_context_payload(context_payload)
        agent_role = resolve_agent_role(
            invocation_context.as_dict(),
            settings=getattr(self.runtime, "settings", None),
            context_snapshot={"payload": context_payload},
        )
        agent_role_payload = agent_role.as_dict()
        if not continuation:
            self._discard_all_pending_preview_tokens()
        frames = self.queued_messages.pictures
        artifact_consent_payload = (
            dict(self._task_state.origin_turn["artifact_consent_payload"])
            if continuation else self._resolve_artifact_consent_for_turn(
                self.views.frame_attachment.consent_context(context_payload, frames)
            ).as_dict()
        )
        consent_granted = bool(artifact_consent_payload.get("artifact_consent_granted"))
        user_message = self._task_state.origin_turn["user_message"] if continuation else {}
        context_snapshot = self._append_context_snapshot(
            reason="user_message",
            message_id=str(user_message.get("id") or ""),
        )
        context_snapshot_id = str(context_snapshot.get("id") or "")
        chat_request = build_workspace_chat_request(
            self.store,
            text=text,
            invocation_context=invocation_context,
            context_snapshot=context_snapshot,
            settings=getattr(self.runtime, "settings", None),
            user_message_id=str(user_message.get("id") or ""),
            artifact_consent_granted=consent_granted,
            consent_covers_reads=consent_granted and self._controlled_execution == "external",
            retained_attachment_context=(self._task_state.request.as_dict()["attachment_context"]
                                         if continuation else None),
            history=self._prepared_history if continuation else None,
        )
        if not continuation:
            chat_request = replace(chat_request, selected_skill_paths=self.skills_controller.selected_paths(text))
        if continuation:
            grant = self._delegated_execution.grant
            if self._task_state.runtime_session is not None or (grant is not None and not grant.revoked_reason):
                self._delegated_execution.require_current()
            chat_request = self._task_state.resume(chat_request, project_path=str(context_payload.get("project_path") or ""))
            chat_request = self.queued_messages.rejoin(self._delegated_execution.decorate(chat_request))
        else:
            chat_request = self.views.frame_attachment.attach_to(chat_request, frames)
            if not text and not chat_request.transient_images:
                self.views.status_label.setText(self.tr("Для отправки изображения без текста разрешите его передачу."))
                self._refresh_transcript_view()
                return False
            prepare_request = getattr(self.runtime, "prepare_chat_request", None)
            if callable(prepare_request):
                chat_request = prepare_request(chat_request)
            from ..conversations.coordination import conversation_coordinator
            conversation_coordinator().cancel_descendants(self)
            chat_request = self._delegated_execution.begin(
                chat_request, mode="manual" if getattr(self, "_coordination_managed", False)
                else str(self.views.task_mode_combo.currentData()),
            )
            self.views.task_mode_combo.set_full_access_available(self._delegated_execution.permission_policy.full_access)
            # Failed image admission must not become a user turn in history.
            user_message, chat_request = self.queued_messages.begin(
                chat_request, text=text, input_channel=input_channel, metadata={
                    "surface": context_payload.get("source", "workspace"),
                    "input_channel": input_channel,
                    "competence": context_payload.get("competence", "agent"),
                    "project_path": context_payload.get("project_path", ""),
                    "agent_role": agent_role_payload, "artifact_consent": artifact_consent_payload,
                })
            chat_request = replace(chat_request, user_message_id=str(user_message.get("id") or ""))
        if hasattr(self, "_coordination_allowed_actions"):
            invocation = dict(chat_request.invocation_context)
            permitted = set(self._coordination_allowed_actions)
            original = invocation.get("allowed_actions") or ()
            if original or dict(invocation.get("policy_gates") or {}).get("enforce_allowed_actions"):
                permitted.intersection_update(original)
            invocation["allowed_actions"] = sorted(permitted)
            invocation["policy_gates"] = {**dict(invocation.get("policy_gates") or {}),
                                          "enforce_allowed_actions": True}
            chat_request = replace(chat_request, invocation_context=invocation)
        compact_request = compact_chat_request(chat_request)
        chat_request_id = str(compact_request.get("request_id") or "")
        self.store.append_timeline_event(
            kind="task_continued" if continuation else "user_message",
            surface=str(context_payload.get("source") or "workspace"),
            competence=str(context_payload.get("competence") or "agent"),
            role_used=agent_role.key,
            message_id=str(user_message.get("id") or ""),
            metadata={
                "subject_id": context_payload.get("subject_id", ""),
                "project_path": context_payload.get("project_path", ""),
                "agent_role": agent_role_payload,
                "context_snapshot_id": context_snapshot_id,
                "artifact_consent": artifact_consent_payload,
                "chat_request": compact_request,
            },
        )
        self._refresh_transcript_view()
        if input_channel not in {"continuation", "queue"}:
            self.task_submitted.emit(text)

        typed = self.queued_messages.typed or (
            text, () if continuation else self.views.frame_attachment.snapshot_draft())
        self._pending_chat_turns[chat_request_id] = {
            # Geometry commands address the current Canvas even without a model image attachment.
            "history_frames": turn_frames(self.runtime, chat_request),
            "context_payload": context_payload,
            "agent_role_payload": agent_role_payload,
            "agent_role_key": agent_role.key,
            "artifact_consent_payload": artifact_consent_payload,
            "user_message": user_message,
            "context_snapshot_id": context_snapshot_id,
            "compact_request": compact_request,
            "submitted_text": typed[0],
            "draft_frames": typed[1],
            "input_channel": input_channel,
        }
        self._usage_accumulator.begin_turn(chat_request_id)
        self.views.set_usage(self._usage_accumulator.snapshot())
        if not continuation:
            self._task_state.begin(chat_request, self._pending_chat_turns[chat_request_id])
            self._last_action = ("", None)
        self._persist_task_state()
        self.views.status_label.setText(self.tr("Обрабатывается команда внешнего MCP-клиента…")
            if getattr(self, "_controlled_execution", "") == "external"
            else self.tr("Агент обрабатывает запрос..."))
        self.views.set_chat_input_enabled(False, can_stop=True)
        self._refresh_history()
        self._refresh_timeline_view()

        try:
            self._place_observer = observe_agent_turn(
                self.runtime, self.store.session_id, self.connected_dialogue, continuation=continuation)
            if external_submission:
                self._chat_execution.start_external(chat_request, self.context,
                    root=self.store.paths.session_dir / "external",
                    status_provider=lambda: self._task_state.snapshot(),
                    activate_desktop=not bool(getattr(self, "_controlled_execution", "")),
                    conversation=self._controlled_conversation)
                self.views.status_label.setText(self.tr(
                    "Ожидание команд внешнего MCP-клиента. Встроенная модель не запускается.")
                    if getattr(self, "_controlled_execution", "") == "external"
                    else self.tr("Подготавливается переход в Codex… Кнопка остановки отзывает подключение."))
            elif getattr(self, "_controlled_execution", "") == "external":
                self._chat_execution.continue_external(chat_request, self.context)
            else:
                self._chat_execution.start(chat_request, self.context)
        except BaseException:
            self._pending_chat_turns.pop(chat_request_id, None)
            self._task_state.cancel()
            self._delegated_execution.revoke("start_failed")
            raise
        if input_channel not in {"continuation", "queue", "coordination"}:
            self.queued_messages.clear_draft(text)
        if not getattr(self, "_controlled_execution", ""):
            self._compact_chat.begin_task(self._task_state.task_id)
        return True

    def _restore_failed_submission(self) -> None:
        self.views.set_chat_input_enabled(not self._chat_execution.busy,
                                          can_stop=self._chat_execution.busy)

    def _restore_failed_draft(self, pending) -> None:
        if (pending.get("input_channel") in {"control", "continuation"}
                or not self.queued_messages.returns_draft(_mapping(pending.get("user_message")).get("id"))):
            return  # The person did not type it, or it waits in the dialogue.
        # Do not overwrite a new draft composed since this request was sent.
        if not self.views.task_edit.toPlainText():
            self.views.task_edit.show_draft(str(pending.get("submitted_text") or ""))
            if not self.views.frame_attachment.frames:
                self.views.frame_attachment.restore_draft(pending.get("draft_frames", ()))

    @Slot(str, str)
    def _on_chat_worker_progress(self, request_id: str, message: str) -> None:
        text = str(message or "").strip()
        if text:
            self._update_pending_stream_progress(request_id, text)
            self.views.status_label.setText(text)
            self._last_action = (text, datetime.now())
            conversation_coordinator().dialogues_changed.emit()

    @Slot(str, str)
    def _on_chat_worker_stream_delta(self, request_id: str, delta: str) -> None:
        text = str(delta or "")
        if not text:
            return
        if not request_id:
            return
        pending = self._pending_chat_turns.get(request_id)
        if pending is None:
            return
        stream_message = self._pending_stream_messages.get(request_id)
        if stream_message is None:
            context_payload = _mapping(pending.get("context_payload"))
            agent_role_payload = _mapping(pending.get("agent_role_payload"))
            stream_message = {
                "id": f"stream_{request_id}",
                "session_id": self.store.session_id,
                "role": "assistant",
                "kind": "stream",
                "content": "",
                "metadata": {
                    "surface": context_payload.get("source", "workspace"),
                    "competence": context_payload.get("competence", "agent"),
                    "agent_role": agent_role_payload,
                    "chat_request_id": request_id,
                    "streaming_state": "partial",
                },
                "created_at": "",
            }
            self._pending_stream_messages[request_id] = stream_message
        stream_message["content"] = str(stream_message.get("content") or "") + text
        self._refresh_transcript_view()

    @Slot(str)
    def _on_chat_worker_finished(self, request_id: str) -> None:
        self._pending_stream_messages.pop(str(request_id or ""), None)
        self.views.set_chat_input_enabled(
            not self._chat_execution.busy,
            can_stop=self._chat_execution.busy or self._chat_execution.external is not None
                     or self._task_state.phase in {"awaiting_confirmation", "awaiting_job"},
        )
        controlled = bool(getattr(self, "_controlled_execution", ""))
        self._finish_project_moves()
        with self._one_history_publication():
            self._task_interaction.present_next()
            self._delegated_execution.apply_pending()
            self._task_interaction.notify_review()
            self._resume_after_confirmation()
        if controlled and self._task_state.phase in {"completed", "failed", "cancelled"}:
            self._delegated_execution.revoke("control_task_terminal")
            self._chat_execution.cancel()
        self._refresh_transcript_view()
        self.queued_messages.schedule()
        if controlled:
            self.controlled_lifecycle_changed.emit()

    @Slot(object)
    def _on_chat_worker_result(
        self,
        chat_result: object,
    ) -> None:
        request_id = (
            chat_result.request_id
            if isinstance(chat_result, AgentChatResult)
            else ""
        )
        if not isinstance(chat_result, AgentChatResult):
            logger.error(
                "agent.workspace.invalid_chat_worker_result "
                "request_id=%s type=%s",
                request_id,
                type(chat_result).__name__,
            )
            self.views.status_label.setText(
                self.tr("Агент вернул некорректный результат.")
            )
            return
        if chat_result.session_id != self.store.session_id:
            logger.warning("agent.workspace.foreign_conversation_result")
            return
        pending = self._pending_chat_turns.pop(str(request_id or ""), None)
        if pending is None:
            logger.error(
                "agent.workspace.missing_pending_chat_turn request_id=%s",
                request_id,
            )
            self.views.status_label.setText(
                self.tr("Не найден ожидаемый ход диалога агента: {request_id}").format(
                    request_id=request_id
                )
            )
            return
        if chat_result.status in {"blocked", "failed", "cancelled"}:
            self._restore_failed_draft(pending)
        self._task_state.observe(chat_result)
        if self._task_state.phase == "completed":
            self._answered_at = datetime.now(timezone.utc).isoformat()
        elif self._task_state.phase == "failed":
            self._failed_at = datetime.now(timezone.utc).isoformat()
        if getattr(self, "_controlled_execution", ""):
            self._controlled_last_result = {"status": chat_result.status, "answer": chat_result.answer,
                "request_id": chat_result.request_id, "error_code": str(chat_result.diagnostics.get("code") or "")}
        self._usage_accumulator.observe(
            chat_result.usage, request_id=str(chat_result.request_id or "")
        )
        self.views.set_usage(self._usage_accumulator.snapshot())
        with self._one_history_publication():
            self._persist_task_state()
            self._record_chat_result(chat_result, pending)
        from ..conversations.coordination import conversation_coordinator
        conversation_coordinator().observe_result(self, chat_result)

    def _proposal_reply_fallback(self):
        return self.tr("Подготовлено предложение. Проверьте его в разделе «Действия» "
                       "и подтвердите применение.")

    def _record_chat_result(
        self,
        chat_result: AgentChatResult,
        pending: Mapping[str, Any],
    ) -> None:
        context_payload = _mapping(pending.get("context_payload"))
        agent_role_payload = _mapping(pending.get("agent_role_payload"))
        agent_role_key = str(
            pending.get("agent_role_key")
            or agent_role_payload.get("key")
            or context_payload.get("competence")
            or "agent"
        )
        artifact_consent_payload = _mapping(pending.get("artifact_consent_payload"))
        user_message = _mapping(pending.get("user_message"))
        context_snapshot_id = str(pending.get("context_snapshot_id") or "")
        compact_request = _mapping(pending.get("compact_request"))
        chat_request_id = str(compact_request.get("request_id") or chat_result.request_id)
        chat_result_payload = chat_result.as_dict()
        diagnostics = dict(chat_result.diagnostics or {})
        usage = dict(chat_result.usage.get("turn") or chat_result.usage or {})
        answer = chat_result.answer
        if not answer.strip():
            if (chat_result.status == "awaiting_confirmation"
                    and proposed_actions_from_chat_result(chat_result)):
                answer = self._proposal_reply_fallback()
            else:
                answer = self.tr("Агент не вернул текст ответа.")
        streamed = str(self._pending_stream_messages.get(chat_request_id, {}).get("content") or "").strip()
        # Preserve the visible progress separately; never repeat the completed
        # response in its disclosure or delete it from the saved transcript.
        activity_text = streamed.removesuffix(answer.strip()).strip() if streamed else ""
        proposals = proposed_actions_from_chat_result(chat_result)
        turn_history = pending.get("history_frames", {})
        frames = {action.action_id: action_frame(self.runtime, action, turn_history)
                  for action in proposals} if self.connected_task else {}
        delivered = (diagnostics.get("delivered_images") or {}).get("items", ())
        linked_frames = [turn_history[item["id"]] for item in delivered
                         if self.connected_task and item.get("id") in turn_history]
        linked_frames.extend(frame for frame in frames.values() if frame and frame not in linked_frames)
        agent_message = self.queued_messages.answer(
            self._task_state.phase,
            role="assistant",
            content=answer,
            metadata={
                "surface": context_payload.get("source", "workspace"),
                "competence": context_payload.get("competence", "agent"),
                "project_path": context_payload.get("project_path", ""),
                "agent_role": agent_role_payload,
                "code": diagnostics.get("code", ""),
                "chat_request_id": chat_request_id,
                "chat_result_status": chat_result.status,
                "task_memory": self._task_state.snapshot(),
                "activity_text": activity_text,
                **({"history_frames": linked_frames} if linked_frames else {}),
                "profile_id": diagnostics.get("profile_id", ""),
                "model": diagnostics.get("model", ""),
                "latency_ms": diagnostics.get("latency_ms", 0),
                "total_tokens": usage.get("total_tokens"),
                "usage_complete": usage.get("usage_complete", False),
                "cost_usd": usage.get("cost_usd", ""),
            },
        )
        self.store.append_timeline_event(
            kind="agent_response",
            surface=str(context_payload.get("source") or "workspace"),
            competence=str(context_payload.get("competence") or "agent"),
            role_used=agent_role_key,
            message_id=str(agent_message.get("id") or ""),
            metadata={
                "diagnostics": diagnostics,
                "project_path": context_payload.get("project_path", ""),
                "agent_role": agent_role_payload,
                "context_snapshot_id": context_snapshot_id,
                "artifact_consent": artifact_consent_payload,
                "chat_request": compact_request,
                "chat_result": _compact_chat_result_payload(
                    chat_result_payload,
                    message_id=str(agent_message.get("id") or ""),
                ),
            },
        )
        action_record = self._append_action_record_for_response(
            answer=answer,
            diagnostics=diagnostics,
            context_payload=context_payload,
            user_message=user_message,
            agent_message=agent_message,
            warnings=tuple(chat_result.warnings or ()),
        )
        if action_record is not None:
            self.store.append_timeline_event(
                kind="action_recorded",
                surface=str(context_payload.get("source") or "workspace"),
                competence=str(context_payload.get("competence") or "agent"),
                role_used=agent_role_key,
                action_id=str(action_record.get("id") or ""),
                message_id=str(agent_message.get("id") or ""),
                metadata={
                    "action_kind": action_record.get("action_kind", ""),
                    "status": action_record.get("status", ""),
                    "error_code": action_record.get("error_code", ""),
                    "project_path": context_payload.get("project_path", ""),
                    "agent_role": agent_role_payload,
                },
            )
        prepared_records = self._append_proposed_action_records(
            proposed_actions=proposals,
            frames=frames,
            attachments=turn_history,
            context_payload=context_payload,
            agent_message=agent_message,
        )
        self._delegated_execution.queue(prepared_records)
        self._task_interaction.queue(prepared_records)
        codegen_delivery_error = ""
        if chat_result.status == "completed":
            resolver = getattr(
                self.runtime,
                "resolve_codegen_consultation_answer",
                None,
            )
            if callable(resolver):
                try:
                    delivered = bool(resolver(context_payload, answer=answer))
                    if delivered:
                        self.store.append_timeline_event(
                            kind="codegen_action_request_resolved",
                            surface=str(context_payload.get("source") or "workspace"),
                            competence="codegen",
                            role_used=agent_role_key,
                            message_id=str(agent_message.get("id") or ""),
                            metadata={"responder": "ai_agent"},
                        )
                except Exception as exc:
                    codegen_delivery_error = str(exc)
                    logger.exception("agent.workspace.codegen_response_delivery_failed")
                    self.store.append_timeline_event(
                        kind="codegen_action_request_resolution_failed",
                        surface=str(context_payload.get("source") or "workspace"),
                        competence="codegen",
                        role_used=agent_role_key,
                        message_id=str(agent_message.get("id") or ""),
                        metadata={"error": codegen_delivery_error},
                    )
        self._pending_stream_messages.pop(chat_request_id, None)
        self._record_chat_turn_process_files(
            chat_result=chat_result,
            pending=pending,
            context_payload=context_payload,
            user_message=user_message,
            agent_message=agent_message,
            action_record=action_record,
        )
        self._refresh_transcript_view()
        if codegen_delivery_error:
            self.views.status_label.setText(
                self.tr(
                    "Ответ готов, но не доставлен в Screph Code: {error}"
                ).format(error=codegen_delivery_error)
            )
        else:
            self.views.status_label.setText(_chat_result_status_text(chat_result))
        self._write_session_summary()
        self._refresh_actions_view()
        self._refresh_context_view()
        self._refresh_history()
        self._refresh_timeline_view()


    def _reload_from_store(self) -> None:
        self._usage_accumulator.reset()
        for event in self.store.iter_timeline():
            if str(event.get("kind") or "") != "agent_response":
                continue
            metadata = _mapping(event.get("metadata"))
            result = _mapping(metadata.get("chat_result"))
            usage = _mapping(result.get("usage"))
            request_id = str(result.get("request_id") or event.get("message_id") or "")
            if usage:
                self._usage_accumulator.restore(usage, request_id=request_id)
        self.views.set_usage(self._usage_accumulator.snapshot())
        self._refresh_transcript_view()
        self._refresh_hints_view()
        self._refresh_actions_view()
        self._refresh_context_view()
        self._refresh_history()
        self._refresh_timeline_view()
        self.queued_messages.schedule()

    def _recover_pending_actions_after_restart(self) -> None:
        if self.history_read_only:
            return
        records = self.store.load_recoverable_actions(limit=500)
        if not records:
            return
        preview_required = sum(
            1 for record in records if _record_has_preview_token_digest(record)
        )
        if preview_required:
            self._workspace_state_error = self.tr(
                "Восстановлены действия без одноразового preview token: "
                "{count}. Перед применением повторите preview."
            ).format(count=preview_required)
        else:
            self._workspace_state_error = self.tr(
                "Восстановлены действия, ожидающие подтверждения: {count}."
            ).format(count=len(records))

    def _refresh_transcript_view(self) -> None:
        if self.connected_dialogue and not self._compact_chat.compact:
            return  # Its page reads the messages itself.
        messages = list(self.store.load_messages(limit=200))
        for request_id in tuple(sorted(self._pending_stream_messages.keys())):
            pending = self._pending_stream_messages.get(request_id)
            if pending:
                messages.append(dict(pending))
        self._compact_chat.update_messages(messages)
        if not self.connected_dialogue:
            self.views.set_messages(messages)

    def _refresh_actions_view(self) -> None:
        self._refresh_artifacts_view()
        self._refresh_action_cards()

    @Slot()
    def _show_region_review(self) -> None:
        self.views.show_region_review()
        self._refresh_transcript_view()

    @Slot()
    def _show_decisions(self) -> None:
        self._task_interaction.show_decisions()

    def _refresh_action_cards(self) -> None:
        self._show_decisions()
        if self._defer_log_page(self.views.actions_scroll, self._refresh_action_cards):
            return
        records = self.store.load_resolved_actions(limit=100)
        from ..conversations.coordination import conversation_coordinator
        if not self.history_read_only or conversation_coordinator().owner_window(
                self.store.session_id, self.store.sessions_root) is None:
            records = _mark_preview_required_after_restart(
                records,
                pending_record_ids=set(self._pending_preview_tokens),
            )
        self.views.actions_list.set_records(records)

    def _refresh_hints_view(self) -> None:
        pruned = self._prune_stale_hints_for_inbox()
        if pruned:
            self._append_pruned_hints_timeline(pruned)
        pending_hints = getattr(self.runtime, "pending_hints", None)
        if not callable(pending_hints):
            self.views.hints_list.set_hints(())
            self.views.set_hints_count(0)
            self.views.set_hints_digest({})
            return
        try:
            hints = tuple(pending_hints(limit=50))
        except Exception as exc:
            logger.exception("agent.workspace.pending_hints_failed")
            self.views.status_label.setText(
                self.tr("Не удалось загрузить подсказки агента: {error}").format(
                    error=exc
                )
            )
            self.views.hints_list.set_hints(())
            self.views.set_hints_count(0)
            self.views.set_hints_digest({})
            return
        sorted_hints = _sort_hints_for_display(hints)
        filtered_hints = _filter_hints_for_query(
            sorted_hints,
            self.views.hints_filter_edit.text(),
        )
        self.views.hints_list.set_hints(filtered_hints)
        self.views.set_hints_count(len(filtered_hints), total=len(hints))
        self.views.set_hints_digest(self._load_hints_digest(fallback_hints=hints))


    def _load_hints_digest(self, *, fallback_hints: tuple[object, ...]) -> dict:
        pending_hint_digest = getattr(self.runtime, "pending_hint_digest", None)
        if callable(pending_hint_digest):
            try:
                digest = pending_hint_digest()
                if isinstance(digest, dict):
                    return digest
            except Exception as exc:
                logger.exception("agent.workspace.pending_hint_digest_failed")
                self.views.status_label.setText(
                    self.tr("Не удалось собрать сводку подсказок: {error}").format(
                        error=exc
                    )
                )
        return _hint_digest_from_hints(fallback_hints)

    def _current_hint_digest(self) -> dict[str, Any]:
        pending_hints = getattr(self.runtime, "pending_hints", None)
        fallback_hints: tuple[object, ...] = ()
        if callable(pending_hints):
            try:
                fallback_hints = tuple(pending_hints(limit=100))
            except Exception as exc:
                logger.exception("agent.workspace.pending_hints_for_digest_failed")
                self.views.status_label.setText(
                    self.tr("Не удалось загрузить подсказки для сводки: {error}").format(
                        error=exc
                    )
                )
        return self._load_hints_digest(fallback_hints=fallback_hints)


    def _clear_hints_filter(self) -> None:
        self.views.hints_filter_edit.clear()
        self._refresh_hints_view()

    def _register_hint_queue_listener(self) -> None:
        add_listener = getattr(self.runtime, "add_hint_queue_listener", None)
        if not callable(add_listener):
            return
        add_listener(self._on_hint_queue_changed)
        self._hint_queue_listener_registered = True

    def _unregister_hint_queue_listener(self) -> None:
        if not self._hint_queue_listener_registered:
            return
        remove_listener = getattr(self.runtime, "remove_hint_queue_listener", None)
        if callable(remove_listener):
            remove_listener(self._on_hint_queue_changed)
        self._hint_queue_listener_registered = False

    def _on_hint_queue_changed(self) -> None:
        QTimer.singleShot(0, self._refresh_hints_view)

    def _prune_stale_hints_for_inbox(self) -> tuple[object, ...]:
        prune_stale_hints = getattr(self.runtime, "prune_stale_hints", None)
        if not callable(prune_stale_hints):
            return ()
        try:
            return tuple(
                prune_stale_hints(max_age_seconds=HINT_INBOX_TTL_SECONDS)
            )
        except Exception as exc:
            logger.exception("agent.workspace.prune_stale_hints_failed")
            self.views.status_label.setText(
                self.tr("Не удалось очистить устаревшие подсказки: {error}").format(
                    error=exc
                )
            )
            return ()

    def _append_pruned_hints_timeline(self, hints: tuple[object, ...]) -> None:
        if not hints or self.history_read_only:
            return
        context_payload = self._context_payload()
        self.store.append_timeline_event(
            kind="agent_hints_pruned",
            surface=str(context_payload.get("source") or "workspace"),
            competence=str(context_payload.get("competence") or "agent"),
            role_used=str(context_payload.get("competence") or "agent"),
            metadata={
                "pruned_count": len(hints),
                "max_age_seconds": HINT_INBOX_TTL_SECONDS,
                "hint_ids": [
                    str(getattr(hint, "hint_id", "") or "") for hint in hints[:20]
                ],
                "hints": [_hint_history_metadata(hint) for hint in hints[:20]],
                "pruned_hint_digest": _hint_digest_from_hints(hints),
                "hint_digest_after": self._current_hint_digest(),
            },
        )

    def _clear_pending_hints(self) -> None:
        if self._readonly_processing_history():
            return
        pending_hints = getattr(self.runtime, "pending_hints", None)
        clear_hints = getattr(self.runtime, "clear_hints", None)
        if not callable(clear_hints):
            self._show_action_error(
                "agent.workspace.clear_hints_unavailable",
                self.tr("Исполнитель агента не поддерживает очистку подсказок."),
            )
            return
        try:
            hint_rows = (
                tuple(pending_hints(limit=100))
                if callable(pending_hints)
                else ()
            )
            count = len(hint_rows) if hint_rows else self.views.hints_list.card_count()
            digest_before = self._load_hints_digest(fallback_hints=hint_rows)
            clear_hints()
            digest_after = self._current_hint_digest()
            context_payload = self._context_payload()
            self.store.append_timeline_event(
                kind="agent_hints_cleared",
                surface=str(context_payload.get("source") or "workspace"),
                competence=str(context_payload.get("competence") or "agent"),
                role_used=str(context_payload.get("competence") or "agent"),
                metadata={
                    "cleared_count": count,
                    "hint_digest_before": digest_before,
                    "hint_digest_after": digest_after,
                },
            )
            self.views.status_label.setText(
                self.tr("Подсказки очищены: {count}.").format(count=count)
            )
            self._refresh_hints_view()
            self._refresh_history()
            self._refresh_timeline_view()
            self._refresh_settings_view()
        except Exception as exc:
            logger.exception("agent.workspace.clear_hints_failed")
            self._show_action_error(
                "agent.workspace.clear_hints_failed",
                self.tr("Не удалось очистить подсказки агента: {error}").format(
                    error=exc
                ),
            )

    def _refresh_artifacts_view(self) -> None:
        if self.history_read_only:
            self.views.set_artifacts([])
            return
        context_payload = self._context_payload()
        records = self.store.materialize_attachment_records(
            context_payload=context_payload,
            project_path=str(context_payload.get("project_path") or ""),
            retention_mode=self._attachment_retention_mode(),
            artifact_ref_limit=200,
        )
        self.views.set_artifacts(records)

    @contextmanager
    def _one_history_publication(self):
        """Publish the session index and its panels once for one GUI operation.

        The index, the session list and the context panel restate the session
        history. Republishing them after every saved record made each agent
        step slower than the previous one. The records themselves are written
        at once.
        """
        self._history_scope_depth += 1
        try:
            with self.store.defer_session_index_updates():
                yield
        finally:
            self._history_scope_depth -= 1
            if not self._history_scope_depth:
                pending, self._history_scope_pending = self._history_scope_pending, frozenset()
                try:
                    if "context" in pending:
                        self._refresh_context_view()
                    if "history" in pending:
                        self._refresh_history()
                except Exception:
                    logger.exception("agent.workspace.history_panels_refresh_failed")

    def _refresh_context_view(self) -> None:
        if self._history_scope_depth:
            self._history_scope_pending |= {"context"}
            return
        if self._defer_log_page(self.views.context_view, self._refresh_context_view):
            return
        recent_snapshots = self.store.load_context_snapshots(limit=20)
        payload = {
            "current_context": self._context_payload(),
            "task_memory": self._task_state.snapshot(),
            "context_snapshots_dir": str(self.store.paths.context_snapshots_dir),
            "recent_snapshots": [_compact_context_snapshot(snapshot) for snapshot in recent_snapshots],
        }
        self.views.set_context(payload)

    def _refresh_history(self) -> None:
        if self._history_scope_depth:
            self._history_scope_pending |= {"history"}
            return
        self.conversations.refresh()

    def _may_decide(self) -> bool:
        """An action of a connected agent waits in the window of its task; a card beside it leads there."""
        from ..conversations.coordination import conversation_coordinator
        if self.history_read_only and conversation_coordinator().focus(self.store.session_id, requester=self):
            return False
        return not self._readonly_processing_history()

    def _apply_action_record(self, record: object) -> None:
        if not self._may_decide():
            return
        if self._task_interaction.is_question(_mapping(record)):
            self._task_interaction.present(record)
            return
        if _record_requires_repreview(record):
            self._repreview_action_record(record)
            return
        pending_token = self._take_pending_preview_token(record)
        try:
            request = _action_request_from_record(
                record,
                context=self.context,
                preview_token=pending_token[0] if pending_token else "",
            )
            request, blocked = self._resolve_pending_tool_preview(record, pending_token, request)
            from .settings_history import settings_action_origin
            with settings_action_origin(self, request):
                result = blocked or self._apply_agreed_action(request, by_person=True)
            self._append_action_result(
                phase="apply",
                result=result,
                source_record=_mapping(record),
                request=request,
            )
        except Exception as exc:
            logger.exception("agent.workspace.apply_action_failed")
            self._show_action_error(
                "agent.workspace.apply_failed",
                self.tr("Не удалось применить действие агента: {error}").format(
                    error=exc
                ),
            )
        finally:
            self._discard_pending_preview_token(pending_token)

    def _accept_hint(self, hint: object) -> None:
        if self._readonly_processing_history():
            return
        try:
            if (getattr(hint, "event_kind", "") == CODEGEN_ACTION_REQUEST_EVENT
                    and not hint.response.proposed_actions and self.has_live_task()):
                self.explain_unfinished_task()  # The request stays in the list of hints.
                return
            digest_before = self._current_hint_digest()
            candidate = self._consume_hint(hint)
            if candidate is None:
                return
            digest_after = self._current_hint_digest()
            if (
                candidate.event_kind == CODEGEN_ACTION_REQUEST_EVENT
                and not tuple(candidate.response.proposed_actions or ())
            ):
                context = _context_from_runtime_hint(
                    self.runtime,
                    candidate,
                    session_id=self.store.session_id,
                )
                if context is not None:
                    self.set_invocation_context(context)
                self.set_initial_task(_chat_task_from_hint(candidate))
                self.views.status_label.setText(
                    self.tr("Запрос Screph Code перенесён в диалог агента.")
                )
                self._refresh_hints_view()
                self._refresh_history()
                self._refresh_timeline_view()
                return
            context_payload = self._context_payload()
            agent_message = self.store.append_message(
                role="assistant",
                content=(
                    candidate.response.answer
                    or self.tr("Агент подготовил подсказку.")
                ),
                metadata={
                    "surface": context_payload.get("source", "workspace"),
                    "competence": context_payload.get("competence", "agent"),
                    "project_path": context_payload.get("project_path", ""),
                    "code": "agent.hint_consumed",
                    **_hint_history_metadata(candidate),
                },
            )
            self.store.append_timeline_event(
                kind="agent_hint_consumed",
                surface=str(context_payload.get("source") or "workspace"),
                competence=str(context_payload.get("competence") or "agent"),
                role_used=str(context_payload.get("competence") or "agent"),
                message_id=str(agent_message.get("id") or ""),
                metadata={
                    **_hint_history_metadata(candidate),
                    "hint_digest_before": digest_before,
                    "hint_digest_after": digest_after,
                },
            )
            records = self._append_proposed_action_records(
                proposed_actions=tuple(candidate.response.proposed_actions or ()),
                context_payload=context_payload,
                agent_message=agent_message,
            )
            if records:
                self.views.show_dialogue()
                self.views.status_label.setText(
                    self.tr("Подсказка перенесена в действия: {count}.").format(
                        count=len(records)
                    )
                )
            else:
                self.views.status_label.setText(self.tr("Подсказка перенесена в диалог."))
            self._write_session_summary()
            self._refresh_transcript_view()
            self._refresh_hints_view()
            self._refresh_actions_view()
            self._refresh_history()
            self._refresh_timeline_view()
        except Exception as exc:
            logger.exception("agent.workspace.accept_hint_failed")
            self._show_action_error(
                "agent.workspace.accept_hint_failed",
                self.tr("Не удалось принять подсказку агента: {error}").format(
                    error=exc
                ),
            )

    def _open_hint_in_chat(self, hint: object) -> None:
        if self._readonly_processing_history():
            return
        if self.has_live_task():
            self.explain_unfinished_task()  # The hint stays in the list.
            return
        try:
            digest_before = self._current_hint_digest()
            candidate = self._consume_hint(hint)
            if candidate is None:
                return
            digest_after = self._current_hint_digest()
            hint_context = _context_from_runtime_hint(
                self.runtime,
                candidate,
                session_id=self.store.session_id,
            )
            if hint_context is not None:
                self.set_invocation_context(hint_context)
            context_payload = self._context_payload()
            self.set_initial_task(_chat_task_from_hint(candidate))
            self.store.append_timeline_event(
                kind="agent_hint_opened_in_chat",
                surface=str(context_payload.get("source") or "workspace"),
                competence=str(context_payload.get("competence") or "agent"),
                role_used=str(context_payload.get("competence") or "agent"),
                metadata={
                    **_hint_history_metadata(candidate),
                    "hint_digest_before": digest_before,
                    "hint_digest_after": digest_after,
                },
            )
            self.views.status_label.setText(
                self.tr("Подсказка перенесена в поле запроса диалога.")
            )
            self._refresh_hints_view()
            self._refresh_history()
            self._refresh_timeline_view()
        except Exception as exc:
            logger.exception("agent.workspace.open_hint_in_chat_failed")
            self._show_action_error(
                "agent.workspace.open_hint_in_chat_failed",
                self.tr("Не удалось перенести подсказку в диалог: {error}").format(
                    error=exc
                ),
            )

    def _dismiss_hint(self, hint: object) -> None:
        if self._readonly_processing_history():
            return
        try:
            digest_before = self._current_hint_digest()
            if str(getattr(hint, "event_kind", "") or "") == CODEGEN_ACTION_REQUEST_EVENT:
                reject = getattr(
                    self.runtime,
                    "reject_codegen_action_request_hint",
                    None,
                )
                if not callable(reject) or not reject(
                    str(getattr(hint, "event_id", "") or "")
                ):
                    raise RuntimeError(
                        "Codegen action request could not be rejected"
                    )
            candidate = self._consume_hint(hint)
            if candidate is None:
                return
            digest_after = self._current_hint_digest()
            context_payload = self._context_payload()
            self.store.append_timeline_event(
                kind="agent_hint_dismissed",
                surface=str(context_payload.get("source") or "workspace"),
                competence=str(context_payload.get("competence") or "agent"),
                role_used=str(context_payload.get("competence") or "agent"),
                metadata={
                    **_hint_history_metadata(candidate),
                    "hint_digest_before": digest_before,
                    "hint_digest_after": digest_after,
                },
            )
            self.views.status_label.setText(self.tr("Подсказка скрыта."))
            self._refresh_hints_view()
            self._refresh_history()
            self._refresh_timeline_view()
        except Exception as exc:
            logger.exception("agent.workspace.dismiss_hint_failed")
            self._show_action_error(
                "agent.workspace.dismiss_hint_failed",
                self.tr("Не удалось скрыть подсказку агента: {error}").format(
                    error=exc
                ),
            )

    def _edit_action_record(self, record: object) -> None:
        if not self._may_decide():
            return
        try:
            if not isinstance(record, Mapping):
                raise TypeError("action record must be a mapping")
            task_text = action_record_edit_task(record)
            if not task_text:
                raise ValueError("agent action record has no editable task text")
            context_payload = self._context_payload()
            self.set_initial_task(task_text)
            self.store.append_timeline_event(
                kind="agent_action_opened_for_edit",
                surface=str(context_payload.get("source") or "workspace"),
                competence=str(context_payload.get("competence") or "agent"),
                role_used=str(context_payload.get("competence") or "agent"),
                action_id=str(record.get("id") or ""),
                metadata={
                    "action_kind": str(record.get("action_kind") or ""),
                    "status": str(record.get("status") or ""),
                },
            )
            self.views.status_label.setText(
                self.tr("Действие перенесено в поле запроса для редактирования.")
            )
            self._refresh_history()
            self._refresh_timeline_view()
        except Exception as exc:
            logger.exception("agent.workspace.edit_action_record_failed")
            self._show_action_error(
                "agent.workspace.edit_action_record_failed",
                self.tr("Не удалось открыть действие для редактирования: {error}").format(
                    error=exc
                ),
            )

    def _consume_hint(self, hint: object):
        hint_id = str(getattr(hint, "hint_id", "") or "").strip()
        if not hint_id:
            raise ValueError("agent hint is missing hint_id")
        consume_hint = getattr(self.runtime, "consume_hint", None)
        if not callable(consume_hint):
            raise RuntimeError("runtime does not expose consume_hint")
        consumed = consume_hint(hint_id)
        if consumed is None:
            self.views.status_label.setText(
                self.tr("Подсказка уже обработана: {hint_id}").format(
                    hint_id=hint_id
                )
            )
            self._refresh_hints_view()
            return None
        return consumed

    def _approve_action_record(self, record: object, *, delegated: bool = False) -> ActionResult | None:
        if not self._may_decide():
            return None
        if self._task_interaction.is_question(_mapping(record)):
            self._task_interaction.present(record)
            return None
        if _record_requires_repreview(record):
            self._repreview_action_record(record)
            return
        pending_token = self._take_pending_preview_token(record)
        approval_store = self.store
        approval_task = self._task_state
        approval_task_id = approval_task.task_id
        try:
            approval_context = self._context_payload()
            with approval_store.defer_session_index_updates():
                try:
                    request = _action_request_from_record(
                        record,
                        context=self.context,
                        preview_token=pending_token[0] if pending_token else "",
                    )
                    request, blocked = self._resolve_pending_tool_preview(record, pending_token, request)
                    approval_record = self._append_approval_decision(
                        source_record=_mapping(record),
                        decision="approved",
                        request=request,
                        refresh_summary=False,
                    )
                    if delegated:
                        approval_store.append_timeline_event(
                            kind="delegated_action_authorized",
                            surface=str(getattr(self.context, "source", "")),
                            competence=str(getattr(self.context, "competence", "")),
                            action_id=request.request_id,
                            metadata={"task_id": self._task_state.task_id,
                                      "action_kind": request.kind,
                                      "permission_mode": self._delegated_execution.grant.permission_mode,
                                      "authority": "user_task_scope"},
                        )
                    from .settings_history import settings_action_origin
                    with settings_action_origin(self, request):
                        result = blocked or self._apply_agreed_action(request, by_person=not delegated)
                    if (self._controlled_conversation is not None and not delegated
                            and result.status == ActionStatus.APPLIED):
                        self._controlled_conversation.record_decision(applied=True)
                    current_task = (self.store is approval_store and self._task_state is approval_task
                                    and self._task_state.task_id == approval_task_id)
                    self._append_action_result(
                        phase="approve_apply", result=result, source_record=approval_record, request=request,
                        store=approval_store,
                        context_payload=None if current_task else approval_context,
                        update_task=current_task,
                        refresh_summary=False,
                    )
                    if current_task:
                        # The agent reads what was withdrawn and proposes the action again.
                        withdrawn = result.error_code == "agent.control.message_withdrawn"
                        if self._task_state.decide(request.request_id, decision="approved", result=result,
                                                   retry_blocked=delegated or withdrawn):
                            QTimer.singleShot(0, self._resume_after_confirmation)
                        if not delegated:
                            self._delegated_execution.accept_manual_scope(request, result)
                        self._delegated_execution.observe_applied(request, result)
                        self._persist_task_state()
                        self._restore_chat_input_after_terminal_decision()
                finally:
                    # Only projections wait until the end. Approval precedes
                    # the owner call; result records follow it, even on Stop.
                    self._write_session_summary(store=approval_store)
            self._refresh_history()
            return result
        except Exception as exc:
            logger.exception("agent.workspace.approve_action_failed")
            if (self.store is approval_store and self._task_state is approval_task
                    and self._task_state.task_id == approval_task_id):
                self._show_action_error(
                    "agent.workspace.approve_failed",
                    self.tr("Не удалось подтвердить действие агента: {error}").format(
                        error=exc
                    ),
                )
        finally:
            self._discard_pending_preview_token(pending_token)

    def _connected_name(self) -> str:
        """Of the agent which runs the task; the history of the project shows it."""
        conversation = self._controlled_conversation
        return client_title(conversation.service.holder(conversation.id)["name"] if conversation is not None else CODEX)

    def _apply_agreed_action(self, request: ActionRequest, *, by_person: bool) -> ActionResult:
        """The dialogue can hold back a change of its task, and keeps what became of it."""
        def execute() -> ActionResult:
            observer = self._place_observer
            if observer is None or observer.session_id != self.store.session_id:
                return self.runtime.apply_action(request)
            if request.kind == "capture.seek_frame":
                return observer.apply_seek(self.runtime, request)
            if request.kind == "image_edit.apply_operation":
                return observer.apply_edit(self.runtime, request)
            result = self.runtime.apply_action(request)
            if request.kind == "cv.run_current":
                observer.run_started(self.runtime, result)
            return result

        def apply() -> ActionResult:
            return self._action_presentation.execute(request, execute)

        conversation = self._controlled_conversation
        competence = getattr(_action_spec_for_kind(request.kind, self.runtime), "competence", "agent")
        if conversation is None:
            return self.queued_messages.change(request, competence, apply, by_person=by_person)
        refused = conversation.change_refusal()
        if refused is not None:
            return ActionResult.blocked(
                kind=request.kind, competence=competence, code=str(refused),
                message=self.tr("Действие не применено: агент остановлен или его сообщение отозвано."))
        status = "unknown"
        try:
            result = apply()
            status = ActionStatus(result.status).value
            return result
        finally:
            # The call of an external agent has begun this change; the model of Screph has only proposed it.
            conversation.record_change(request.kind, status, begins=self._controlled_execution == "embedded")

    def _repreview_action_record(self, record: object) -> None:
        if not self._may_decide():
            return
        try:
            request = _action_request_from_record(
                record,
                context=self.context,
                confirmed=False,
            )
            result = self.runtime.preview_action(request)
            self._append_action_result(
                phase="repreview_after_restart",
                result=result,
                source_record=_mapping(record),
                request=request,
            )
        except Exception as exc:
            logger.exception("agent.workspace.repreview_action_failed")
            self._show_action_error(
                "agent.workspace.repreview_failed",
                self.tr(
                    "Не удалось повторить предпросмотр действия агента: {error}"
                ).format(error=exc),
            )

    def _reject_action_record(self, record: object) -> None:
        if not self._may_decide():
            return
        if self._task_interaction.is_question(_mapping(record)):
            self._task_interaction.clear()
        pending_token = self._take_pending_preview_token(record)
        try:
            request = _action_request_from_record(
                record,
                context=self.context,
                preview_token=pending_token[0] if pending_token else "",
            )
            reject_codegen = getattr(
                self.runtime,
                "reject_codegen_agent_action",
                None,
            )
            if callable(reject_codegen):
                reject_codegen(request)
            self._append_approval_decision(
                source_record=_mapping(record),
                decision="rejected",
                request=request,
            )
            self._task_state.decide(request.request_id, decision="rejected", kind=request.kind)
            if self._place_observer is not None:
                self._place_observer.decide(request.request_id, "rejected")
            if self._controlled_conversation is not None:
                self._controlled_conversation.record_decision(applied=False)
            elif not self._task_state.live:
                self.queued_messages.reject()
            self._persist_task_state()
            self._restore_chat_input_after_terminal_decision()
            self.views.status_label.setText(self.tr("Действие отклонено."))
            self._refresh_actions_view()
            self._refresh_history()
            self._refresh_timeline_view()
        except Exception as exc:
            logger.exception("agent.workspace.reject_action_failed")
            self._show_action_error(
                "agent.workspace.reject_failed",
                self.tr("Не удалось отклонить действие агента: {error}").format(
                    error=exc
                ),
            )
        finally:
            self._discard_pending_preview_token(pending_token)

    def _resume_after_confirmation(self) -> None:
        if (self._chat_execution.busy or self._task_state.phase != "ready_to_resume"
                or self._delegated_execution.waiter.active):
            return
        if self._delegated_execution.defer_for_presentation(self._resume_after_confirmation):
            return
        if self.connected_task and self._prepared_history is None:
            if not self._continuation_history_job.is_running:
                from ..chat.request_builder import read_workspace_chat_history
                paths, competence = self.store.paths, self.context.competence

                def read_history(_request, token):
                    token.checkpoint()
                    store = AgentWorkspaceStore(sessions_root=paths.root, session_id=paths.session_id)
                    return read_workspace_chat_history(store, competence)

                self._continuation_history_job.start("agent.read_continuation_history", read_history,
                    context_revision=self._task_state.request.request_id)
            return
        with self._one_history_publication():
            self.submit_task_text(self._task_state.request.text, input_channel="continuation")

    @Slot(object)
    def _receive_continuation_history(self, result):
        state = self._task_state
        try:
            if (state.phase != "ready_to_resume" or state.request is None
                    or state.request.request_id != result.request.context_revision):
                return
            if not result.ok:
                self._controlled_error = "agent.control.continuation_history_failed"
                state.phase = "blocked"
                self._delegated_execution.revoke(self._controlled_error)
                self._chat_execution.cancel()
                self._persist_task_state()
                self.views.status_label.setText(self.tr("Не удалось прочитать историю для продолжения задачи."))
                return
            self._prepared_history = result.value
            self._resume_after_confirmation()
        finally:
            self._prepared_history = None
            self.controlled_lifecycle_changed.emit()

    def _restore_chat_input_after_terminal_decision(self) -> None:
        if self._task_state.phase not in {"blocked", "cancelled", "failed", "completed"}:
            return
        busy = self._chat_execution.busy
        self.views.set_chat_input_enabled(not busy, can_stop=busy or self._chat_execution.external is not None)

    def _inspect_region_record(self, record: object) -> None:
        from .region_review import AgentRegionReviewDialog

        preview = _mapping(_mapping(_mapping(record).get("metadata")).get("preview_payload"))
        request = self._task_state.request
        frame = next((image for image in request.transient_images if image.image_id == preview.get("image_id")), None) if request else None
        try:
            if frame is None:
                raise ValueError("canvas.frame_source_unavailable")
            self.runtime.require_delivered_image(frame)
            self._close_region_review()
            self._region_review = AgentRegionReviewDialog(frame, preview, self)
            self._region_review.show()
        except (ValueError, RuntimeError):
            self.views.status_label.setText(self.tr("Исходный кадр для просмотра недоступен. Прикрепите его и подготовьте рамки заново."))

    def _close_region_review(self) -> None:
        if self._region_review is not None:
            self._region_review.close()
            self._region_review.deleteLater()
            self._region_review = None

    def _persist_task_state(self, *, refresh_view: bool = True) -> None:
        self._sync_external_reopen()
        self.subject_line.schedule()
        self.queued_messages.schedule()
        conversation_coordinator().dialogues_changed.emit()
        if self.history_read_only:
            return
        self._compact_chat.task_state_changed()
        self.views.continue_edits_btn.setVisible(
            self._task_state.phase == "awaiting_confirmation" and not self._task_interaction.pending)
        if self._task_state.phase != "awaiting_confirmation":
            self._close_region_review()
        if not self._task_state.task_id:
            return
        self._task_state.delegation = self._delegated_execution.summary()
        self.store.write_task_memory(self._task_state.snapshot())
        if refresh_view:
            self._refresh_context_view()

    def _take_pending_preview_token(
        self,
        record: object,
    ) -> tuple[str, str] | None:
        record_id = str(_mapping(record).get("id") or "").strip()
        if not record_id:
            return None
        return self._pending_preview_tokens.pop(record_id, None)

    def _discard_pending_preview_token(
        self,
        pending: tuple[str, str] | None,
    ) -> None:
        if not pending:
            return
        discard_context = getattr(self.runtime, "discard_tool_previews", None)
        if callable(discard_context):
            discard_context(token=pending[0])
        discard = getattr(self.runtime, "discard_preview_token", None)
        if callable(discard):
            discard(pending[0], adapter_key=pending[1])

    def _discard_all_pending_preview_tokens(self) -> None:
        if self._place_observer is not None:
            self._place_observer.cancel_pending()
        self._task_interaction.clear()
        self._close_region_review()
        pending = tuple(self._pending_preview_tokens.values())
        self._pending_preview_tokens.clear()
        for item in pending:
            self._discard_pending_preview_token(item)
        discard_context = getattr(self.runtime, "discard_tool_previews", None)
        if callable(discard_context) and not self.history_read_only:
            discard_context(session_id=self.store.session_id)

    def _resolve_pending_tool_preview(self, record, pending, request):
        """Consume only volatile host authority, never persisted/model context."""
        take = getattr(self.runtime, "take_tool_preview", None)
        if not pending or not callable(take):
            return request, None
        try:
            turn = self._task_state.request
            exact = take(pending[0], request, turn_id=turn.request_id if turn else "",
                         task_id=self._task_state.task_id, context=self.context)
            if exact is not None:
                if (self._task_state.phase != "awaiting_confirmation"
                        or request.request_id not in self._task_state.pending_action_ids):
                    raise ValueError("agent.preview_task_not_current")
                return exact, None
            # CV tool tokens carry a context-bound owner transaction. Their
            # missing host record requires a new preview, not reconstruction.
            metadata = _mapping(_mapping(record).get("metadata"))
            if metadata.get("phase") == "proposed_action" and pending[0].startswith("cvpt_"):
                raise ValueError("agent.preview_authority_missing")
        except (ValueError, RuntimeError, LookupError):
            spec = _action_spec_for_kind(request.kind, self.runtime)
            return request, ActionResult.blocked(kind=request.kind,
                competence=getattr(spec, "competence", "agent"), code="agent.preview_context_stale",
                message=self.tr("Контекст предпросмотра больше не принадлежит текущей задаче или источнику. Подготовьте действие заново."))
        return request, None

    def _revert_action_record(self, record: object) -> None:
        if not self.connected_dialogue and self._readonly_processing_history():
            return
        try:
            token = _revert_token_from_record(record)
            request = ActionRequest(kind=str(token.get("kind") or "agent.revert"), context=self.context)
            result = self._action_presentation.execute(
                request, lambda: self.runtime.revert_action(token, context=self.context))
            self._append_action_result(
                phase="revert",
                result=result,
                source_record=_mapping(record),
                request=None,
            )
        except Exception as exc:
            logger.exception("agent.workspace.revert_action_failed")
            self._show_action_error(
                "agent.workspace.revert_failed",
                self.tr("Не удалось откатить действие агента: {error}").format(
                    error=exc
                ),
            )

    def _refresh_timeline_view(self) -> None:
        if self._defer_log_page(self.views.timeline_view, self._refresh_timeline_view):
            return
        history_store = getattr(self.runtime, "history_store", None)
        if self.connected_dialogue and isinstance(history_store, AgentHistoryStore):
            if self._timeline_job.is_running:
                self._timeline_dirty = True
                return
            from ..history import load_recent_history
            from .history_timeline import render_history_timeline
            paths, action_path = self.store.paths, history_store.history_path

            def read_timeline(_request, token):
                store = AgentWorkspaceStore(sessions_root=paths.root, session_id=paths.session_id)
                events = store.load_timeline(limit=200)
                token.checkpoint()
                return render_history_timeline(events, load_recent_history(action_path, limit=50))

            self._timeline_dirty = False
            self._timeline_job.start("agent.read_request_log", read_timeline, context_revision=self.store.session_id)
            return
        action_rows = history_store.load_recent(limit=50) if history_store is not None else ()
        self.views.set_timeline(self.store.load_timeline(limit=200), action_rows)

    @Slot(object)
    def _receive_timeline(self, result):
        if not self._defer_log_page(self.views.timeline_view, self._refresh_timeline_view):
            if result.request.context_revision == self.store.session_id:
                if result.ok:
                    self.views.show_timeline(*result.value)
                else:
                    self.views.status_label.setText(self.tr("Не удалось обновить журнал запросов."))
            if self._timeline_dirty:
                self._refresh_timeline_view()
        if self._chat_execution.drained:
            self.controlled_lifecycle_changed.emit()

    def _refresh_settings_view(self) -> None:
        load_config = getattr(self.views.settings_view, "load_config", None)
        if callable(load_config):
            try:
                load_config({})
            except Exception as exc:
                logger.exception("agent.workspace.settings_tab_reload_failed")
                self._show_action_error(
                    "agent.workspace.settings_tab_reload_failed",
                    self.tr(
                        "Не удалось обновить вкладку настроек агента: {error}"
                    ).format(error=exc),
                )

    def _agent_settings_manager(self):
        return self._injected_settings_manager

    def _on_workspace_settings_changed(self, settings: dict) -> None:
        settings_manager = self._agent_settings_manager()
        updater = getattr(settings_manager, "update_settings", None)
        if not callable(updater):
            message = self.tr(
                "SettingsManager не поддерживает update_settings для настроек агента."
            )
            logger.error("agent.workspace.settings_update_unavailable")
            self._show_action_error(
                "agent.workspace.settings_update_unavailable",
                message,
            )
            return
        try:
            if not updater(settings):
                message = self.tr("Не удалось сохранить настройки агента.")
                logger.error("agent.workspace.settings_update_failed")
                self._show_action_error(
                    "agent.workspace.settings_update_failed",
                    message,
                )
                return
            self._reload_runtime_settings_after_settings_tab_change()
            self._refresh_external_agent_settings_tabs()
            self.views.status_label.setText(
                self.tr("Настройки агента обновлены.")
            )
        except Exception as exc:
            logger.exception("agent.workspace.settings_update_exception")
            self._show_action_error(
                "agent.workspace.settings_update_exception",
                self.tr(
                    "Не удалось применить настройки агента: {error}"
                ).format(error=exc),
            )

    def _reload_runtime_settings_after_settings_tab_change(self) -> None:
        settings_access = getattr(self.runtime, "settings_access", None)
        load = getattr(settings_access, "load", None)
        if not callable(load):
            raise RuntimeError("Agent runtime settings access is unavailable")
        self.runtime.settings = load()
        self._action_presentation.apply_settings()
        action_router = getattr(self.runtime, "action_router", None)
        if action_router is not None:
            action_router.policy = self.runtime.settings.policy

    def _on_llm_model_selection_changed(self, payload: object) -> None:
        data = payload if isinstance(payload, Mapping) else {}
        self.conversations.select_connection_model(str(data.get("profile_id") or ""), str(data.get("model_id") or ""))
        try:
            self._reload_runtime_settings_after_settings_tab_change()
        except Exception as exc:
            logger.exception("agent.workspace.llm_model_reload_failed")
            self._show_action_error(
                "agent.workspace.llm_model_reload_failed",
                self.tr(
                    "Не удалось обновить runtime после выбора LLM модели: {error}"
                ).format(error=exc),
            )
            return
        data = payload if isinstance(payload, Mapping) else {}
        profile_id = str(data.get("profile_id") or "").strip()
        model_id = str(data.get("model_id") or "").strip()
        if profile_id and model_id:
            self.views.status_label.setText(
                self.tr("Модель этого диалога: {model}").format(model=model_id)
            )
        else:
            self.views.status_label.setText(self.tr("Модель для этого диалога отключена."))

    def _refresh_external_agent_settings_tabs(self) -> None:
        host = self.owner
        candidates = [
            getattr(host, "agent_settings_tab", None),
            getattr(
                getattr(host, "selector_settings_widget", None),
                "agent_tab",
                None,
            ),
        ]
        for tab in candidates:
            if tab is None or tab is self.views.settings_view:
                continue
            load_config = getattr(tab, "load_config", None)
            if callable(load_config):
                load_config({})
        committed = getattr(host, "settings_committed", None)
        emit = getattr(committed, "emit", None)
        if callable(emit):
            emit({"ai_agent": "workspace"})

    def _session_metadata(self, context: AgentContextSnapshot | None = None) -> dict[str, Any]:
        """The place of a dialogue; the open document names a project which has no file yet."""
        context = context or self.context or AgentContextSnapshot(source="workspace", competence="agent")
        metadata = {"surface": context.source, "competence": context.competence,
                    "project_path": str(context.project_path or "")}
        if context.source == "runtime_workbench":
            from ..runtime_session import history_scope
            metadata["runtime_history"] = history_scope(dict(context.metadata or {}))
        elif not metadata["project_path"] and of_open_project(context):
            metadata["document"] = conversation_service().project.document
        return metadata

    def follow_project(self, previous: ConversationProject, path: str, *, whole: bool) -> None:
        """The project got another file: its dialogue goes along. A copy takes only a task in progress."""
        if self.context is None or not of_open_project(self.context):
            return
        self.queued_messages.follow_project(previous, path)
        known = self._project_moves[-1][1] if self._project_moves else str(self.context.project_path or "")
        if known == previous.path and (whole or self.has_live_task()):
            self._project_moves.append((previous, path, whole))
            if not self._chat_execution.turn_running:
                self._finish_project_moves()

    def _finish_project_moves(self) -> None:
        if not self._project_moves:
            return
        from ..conversations.store import ConversationStore

        moves, self._project_moves = self._project_moves, []
        for previous, path, whole in moves:
            if not self.history_read_only and previous.owns(self.store.load_session_metadata()):
                ConversationStore(self.store).accept_project_save(previous.path, path)
                task = self._task_state
                if (whole and previous.document and not previous.path and path
                        and task.phase == "awaiting_confirmation" and task.request is not None):
                    self.runtime.accept_preview_first_save(
                        session_id=self.store.session_id, turn_id=task.request.request_id,
                        task_id=task.task_id, path=path)
            self.context = replace(self.context, project_path=path)
            if self.has_live_task():
                self._task_state.accept_saved_project(path)
                self._delegated_execution.follow_project(path)
        self.conversations.refresh()

    def show_history(self, *, read_only: bool) -> None:
        """What the dialogue in ``store`` is for this window: its own, or one that another owner leads."""
        self.connected_dialogue = ""
        if with_connected_agent(self.store.load_session_metadata()):
            from ..conversations.store import ConversationStore

            self.connected_dialogue = ConversationStore(self.store).read()["conversation_id"]
        self._processing_history_read_only = read_only and not self.connected_dialogue

    @property
    def history_read_only(self) -> bool:
        """The chat of its frame or a connected agent leads the dialogue. A task of that agent writes here."""
        return self._processing_history_read_only or bool(self.connected_dialogue) and not self._controlled_attached

    def _readonly_processing_history(self):
        if getattr(self, "_coordination_history_read_only", False):
            self.views.status_label.setText(self.tr("Сохранённая переписка субагента доступна только для чтения."))
            return True
        if self._processing_history_read_only:
            self.views.status_label.setText(self.tr("История обработки доступна для чтения. Откройте исходную рамку, чтобы продолжить её чат."))
            return True
        if self.history_read_only:
            self._say_connected_agent_leads()
            return True
        return False

    def _say_connected_agent_leads(self) -> None:
        self.views.status_label.setText(self.tr(
            "Этот диалог ведёт подключённый агент. Чтобы обратиться к агенту Screph, откройте другой диалог."))

    def _context_chips(self) -> str:
        if self._processing_history_read_only:
            identity = self.store.load_session_metadata().get("roi_target", {})
            return self.tr("История обработки · исходная рамка {id} · только чтение").format(id=identity.get("element_id", ""))
        payload = self._context_payload()
        chips = [
            f"surface={payload.get('source') or 'workspace'}",
            f"competence={payload.get('competence') or 'agent'}",
        ]
        subject = str(payload.get("subject_id") or "").strip()
        if subject and self._subject_canvas(self.context) is None:  # Otherwise the window states it by name.
            chips.append(f"subject={subject}")
        project_path = str(payload.get("project_path") or "").strip()
        if project_path:
            chips.append(f"project={project_path}")
        return " | ".join(chips)

    def _context_payload(self) -> dict[str, Any]:
        context = self.context
        if context is None:
            return {
                "source": "workspace",
                "competence": "agent",
                "subject_type": "",
                "subject_id": "",
                "project_path": "",
                "session_id": self.store.session_id,
                "metadata": {},
            }
        return {
            "source": context.source,
            "competence": context.competence,
            "subject_type": context.subject_type,
            "subject_id": context.subject_id,
            "project_path": context.project_path,
            "session_id": context.session_id or self.store.session_id,
            "metadata": dict(context.metadata or {}),
        }

    def _invocation_context_payload(
        self,
        context_payload: Mapping[str, Any],
    ) -> AgentInvocationContext:
        settings = getattr(self.runtime, "settings", None)
        competence = str(context_payload.get("competence") or "agent")
        return AgentInvocationContext(
            surface=str(context_payload.get("source") or "workspace"),
            action="chat",
            project_bound=bool(str(context_payload.get("project_path") or "")),
            safety_scope="runtime",
            competence=competence,
            role_hint=competence,
            allowed_actions=tuple(),
            policy_gates=_policy_payload(getattr(settings, "policy", None)),
        )

    def _llm_selector_role(self) -> str:
        from ..chat.roles import llm_feature_for_role

        competence = str(getattr(self.context, "competence", "") or "")
        role = resolve_agent_role({"competence": competence}, settings=getattr(self.runtime, "settings", None))
        return llm_feature_for_role(role.key, competence)

    def _append_context_snapshot(
        self,
        *,
        reason: str,
        message_id: str = "",
        action_id: str = "",
    ) -> dict[str, Any]:
        if self.history_read_only:
            return {}
        payload = self._context_payload()
        return self.store.append_context_snapshot(
            payload,
            reason=reason,
            message_id=message_id,
            action_id=action_id,
            metadata={"source": "workspace"},
        )

    def _attachment_retention_mode(self) -> str:
        settings = getattr(self.runtime, "settings", None)
        return str(
            getattr(settings, "attachment_retention_mode", "metadata_only")
            or "metadata_only"
        )

    def _resolve_artifact_consent_for_turn(
        self,
        context_payload: Mapping[str, Any],
    ) -> AgentArtifactConsentState:
        if hasattr(self, "_controlled_artifact_consent"):
            state = inspect_workspace_artifact_consent(self.store,
                settings=getattr(self.runtime, "settings", None), context_payload=context_payload,
                artifact_consent_granted=self._controlled_artifact_consent)
            if state.prompt_required:
                raise ValueError("agent.control.artifact_consent_required")
            return state
        state = inspect_workspace_artifact_consent(
            self.store,
            settings=getattr(self.runtime, "settings", None),
            context_payload=context_payload,
        )
        if not state.prompt_required:
            return state
        granted = self.queued_messages.consent
        if granted is None:
            granted = self._ask_artifact_consent(state)
        return inspect_workspace_artifact_consent(
            self.store,
            settings=getattr(self.runtime, "settings", None),
            context_payload=context_payload,
            artifact_consent_granted=granted,
            prompt_shown=True,
        )

    def _ask_artifact_consent(self, state: AgentArtifactConsentState) -> bool:
        box = QMessageBox(
            QMessageBox.Icon.Question,
            self.tr("Разрешить артефакты?"),
            self._artifact_consent_dialog_text(state),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            self,
        )
        box.setDefaultButton(QMessageBox.StandardButton.No)
        mark_human_only(box)
        try:
            return box.exec() == QMessageBox.StandardButton.Yes
        finally:
            if isValid(box):  # The window can be destroyed while its question is open.
                box.deleteLater()

    def _artifact_consent_dialog_text(
        self,
        state: AgentArtifactConsentState,
    ) -> str:
        from ..conversations.native_history import native_history_consent_notice

        history_notice = native_history_consent_notice() if state.native_image_history else ""
        if history_notice and not state.artifact_ref_count:
            return history_notice
        lines = [
            self.tr(
                "Для этого запроса доступны ссылки на артефакты. "
                "Разрешить агенту использовать их в текущем запросе?"
            ),
            "",
            self.tr("При включённых изображениях будут переданы их уменьшенные копии. Для остальных артефактов передаются только ссылки."),
            self.tr("Всего ссылок: {count}").format(
                count=state.artifact_ref_count
            ),
        ]
        if state.workspace_artifact_ref_count:
            lines.append(
                self.tr("Из истории workspace: {count}").format(
                    count=state.workspace_artifact_ref_count
                )
            )
        if state.context_artifact_ref_count:
            lines.append(
                self.tr("Из текущего контекста: {count}").format(
                    count=state.context_artifact_ref_count
                )
            )
        if state.preview_refs:
            lines.append("")
            lines.append(self.tr("Первые ссылки:"))
            lines.extend(
                f"- {_artifact_ref_dialog_line(ref)}" for ref in state.preview_refs
            )
        return "\n".join(([history_notice, ""] if history_notice else []) + lines)

    def _append_action_record_for_response(
        self,
        *,
        answer: str,
        diagnostics: dict[str, Any],
        context_payload: dict[str, Any],
        user_message: dict[str, Any],
        agent_message: dict[str, Any],
        warnings: tuple[str, ...],
    ) -> dict[str, Any] | None:
        action_kind = str(diagnostics.get("action_kind") or "").strip()
        if not action_kind:
            return None
        metadata = {
            "diagnostics": diagnostics,
            "warnings": list(warnings),
            "subject_id": context_payload.get("subject_id", ""),
            "project_path": context_payload.get("project_path", ""),
        }
        action_request = diagnostics.get("action_request")
        if isinstance(action_request, Mapping):
            metadata["action_request"] = _stored_action_request_payload(
                action_request
            )
        revert_token = diagnostics.get("revert_token")
        if isinstance(revert_token, Mapping):
            metadata["revert_token"] = dict(revert_token)
        return self.store.append_action_record(
            {
                "action_kind": action_kind,
                "status": str(diagnostics.get("status") or ""),
                "surface": str(context_payload.get("source") or "workspace"),
                "competence": str(
                    context_payload.get("competence") or "agent"
                ),
                "summary": answer,
                "message_id": str(agent_message.get("id") or ""),
                "user_message_id": str(user_message.get("id") or ""),
                "error_code": str(diagnostics.get("error_code") or ""),
                "metadata": metadata,
            }
        )

    def _append_proposed_action_records(
        self,
        *,
        proposed_actions: tuple[ProposedAction, ...],
        context_payload: dict[str, Any],
        agent_message: dict[str, Any],
        frames: Mapping | None = None,
        attachments: Mapping | None = None,
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for action in proposed_actions:
            if not isinstance(action, ProposedAction):
                logger.error(
                    "agent.workspace.invalid_proposed_action type=%s",
                    type(action).__name__,
                )
                continue
            if not str(action.kind or "").strip():
                logger.error(
                    "agent.workspace.invalid_proposed_action missing kind"
                )
                continue
            frame = (frames or {}).get(action.action_id)
            disabled_policy_gate = _proposed_action_disabled_policy_gate(
                action,
                self.runtime,
            )
            requires_confirmation = False
            if disabled_policy_gate:
                status = "blocked"
                error_code = "agent.policy_disabled"
            else:
                requires_confirmation = _proposed_action_requires_confirmation(
                    action,
                    self.runtime,
                )
                status = "blocked" if requires_confirmation else "preview"
                error_code = (
                    "agent.confirmation_required"
                    if requires_confirmation
                    else ""
                )
            record = self.store.append_action_record(
                {
                    "action_kind": action.kind,
                    "status": status,
                    "surface": str(context_payload.get("source") or "workspace"),
                    "competence": action.competence,
                    "title": action.human_title,
                    "summary": _action_record_summary_from_payload(
                        action.kind,
                        _mapping(action.preview_payload),
                        fallback=action.human_summary or action.human_title,
                    ),
                    "message_id": str(agent_message.get("id") or ""),
                    "error_code": error_code,
                    "metadata": {
                        "phase": "proposed_action",
                        **({"history_frame": frame} if frame else {}),
                        "project_path": context_payload.get("project_path", ""),
                        "proposed_action": _proposed_action_payload(action),
                        "action_request": {
                            "kind": action.kind,
                            "input_payload": _mapping(action.input_payload),
                            "request_id": action.action_id,
                            "connected_agent": self.context.connected_agent,
                            "agent_name": self.context.agent_name,
                            "preview_token_digest": _opaque_token_digest(
                                action.preview_token
                            ),
                        },
                        "preview_payload": _mapping(action.preview_payload),
                        "requires_confirmation": requires_confirmation,
                        "policy_gate": disabled_policy_gate,
                    },
                }
            )
            if action.preview_token:
                if not disabled_policy_gate and self._place_observer is not None:
                    self._place_observer.propose(action, attachments or {}, self.runtime)
                action_spec = _action_spec_for_kind(action.kind, self.runtime)
                adapter_key = str(
                    getattr(action_spec, "adapter_key", "") or ""
                ).strip()
                self._pending_preview_tokens[str(record.get("id") or "")] = (
                    action.preview_token,
                    adapter_key,
                )
            self.store.append_timeline_event(
                kind="action_proposed",
                surface=str(context_payload.get("source") or "workspace"),
                competence=action.competence,
                role_used=action.competence,
                action_id=str(record.get("id") or ""),
                message_id=str(agent_message.get("id") or ""),
                metadata={
                    "proposed_action_id": action.action_id,
                    **({"history_frame": frame} if frame else {}),
                    "action_kind": action.kind,
                    "status": status,
                    "requires_confirmation": requires_confirmation,
                    "policy_gate": disabled_policy_gate,
                    "project_path": context_payload.get("project_path", ""),
                },
            )
            records.append(record)
        return records

    def _append_action_result(
        self,
        *,
        phase: str,
        result: ActionResult,
        source_record: Mapping[str, Any],
        request: ActionRequest | None,
        store: AgentWorkspaceStore | None = None,
        context_payload: Mapping[str, Any] | None = None,
        update_task: bool = True,
        refresh_summary: bool = True,
    ) -> dict[str, Any]:
        store = self.store if store is None else store
        spec = _action_spec_for_kind(result.kind, self.runtime)
        if (update_task and request is not None and self._place_observer is not None
                and phase in {"apply", "approve_apply"}):
            self._place_observer.decide(request.request_id, result)
        if update_task and phase in {"apply", "approve_apply", "revert"} and getattr(spec, "risk_level", None) != ActionRiskLevel.READ_ONLY:
            self._task_state.observe_mutation(result)
            self._persist_task_state()
        context_payload = self._context_payload() if context_payload is None else context_payload
        answer = _action_result_answer(phase, result, _action_title(result.kind, self.runtime))
        changed = ({CHANGED_OBJECTS: changed_objects(getattr(self.runtime, "selector_window", None), result.changes)}
                   if result.changes else {})
        request_payload = _action_request_payload(request)
        frame = _mapping(source_record.get("metadata")).get("history_frame")
        if result.preview_token:
            request_payload["preview_token_digest"] = _opaque_token_digest(
                result.preview_token
            )
        agent_message = store.append_message(
            role="assistant",
            content=answer,
            metadata={
                "surface": context_payload.get("source", "workspace"),
                "competence": result.competence,
                "project_path": context_payload.get("project_path", ""),
                "code": result.error_code,
                "action_kind": result.kind,
                "status": result.status.value,
                **({"history_frames": [frame]} if frame else {}),
                **changed,
            },
        )
        record = store.append_action_record(
            {
                "action_kind": result.kind,
                "title": _action_title(result.kind, self.runtime),
                "status": result.status.value,
                "surface": str(context_payload.get("source") or "workspace"),
                "competence": result.competence,
                "summary": _action_record_summary_from_payload(
                    result.kind,
                    _mapping(result.preview_payload) or _mapping(result.output_payload),
                    fallback=answer,
                ),
                "message_id": str(agent_message.get("id") or ""),
                "error_code": result.error_code,
                "metadata": {
                    "phase": phase,
                    **({"history_frame": frame} if frame else {}),
                    "project_path": context_payload.get("project_path", ""),
                    "source_action_record_id": str(source_record.get("id") or ""),
                    "action_request": request_payload,
                    "revert_token": _revert_token_from_result(result),
                    "preview_payload": _mapping(result.preview_payload),
                    "output_payload": _mapping(result.output_payload),
                    "warnings": list(result.warnings or ()),
                },
            }
        )
        if (
            result.status is ActionStatus.PREVIEW
            and result.preview_token
            and update_task
        ):
            action_spec = _action_spec_for_kind(result.kind, self.runtime)
            adapter_key = str(
                getattr(action_spec, "adapter_key", "") or ""
            ).strip()
            self._pending_preview_tokens[str(record.get("id") or "")] = (
                result.preview_token,
                adapter_key,
            )
        store.append_timeline_event(
            kind=f"action_{phase}_result",
            surface=str(context_payload.get("source") or "workspace"),
            competence=result.competence,
            role_used=result.competence,
            action_id=str(record.get("id") or ""),
            message_id=str(agent_message.get("id") or ""),
            metadata={
                "source_action_record_id": str(source_record.get("id") or ""),
                "action_kind": result.kind,
                **({"history_frame": frame} if frame else {}),
                **changed,
                "status": result.status.value,
                "error_code": result.error_code,
                "project_path": context_payload.get("project_path", ""),
            },
        )
        self._record_action_decision(
            phase=phase,
            result=result,
            source_record=source_record,
            action_record=record,
            request=request,
            store=store,
        )
        if not update_task:
            if refresh_summary:
                self._write_session_summary(store=store)
            return record
        self._refresh_transcript_view()
        self.views.status_label.setText(answer)
        if refresh_summary:
            self._write_session_summary(store=store)
        self._refresh_actions_view()
        if refresh_summary:
            self._refresh_history()
        self._refresh_timeline_view()
        return record

    @Slot(str)
    def _on_action_presentation_interrupted(self, kind: str) -> None:
        external_agent_activity().record_interrupted_presentation(kind)
        self.views.status_label.setText(self.tr(
            "Оптимизированная визуализация: показ «{kind}» прерван следующим действием, "
            "чтобы не задерживать агента.").format(kind=kind))

    def _show_action_error(self, code: str, message: str) -> None:
        text = f"{code}: {message}"
        logger.error(text)
        self.views.status_label.setText(text)
        notifications.warning(self, self.tr("Ошибка агента"), text)

    def _write_session_summary(self, *, store: AgentWorkspaceStore | None = None) -> None:
        store = self.store if store is None else store
        try:
            if store.background_publication is not None:
                store.background_publication.request(summary=True)
            else:
                write_workspace_session_summary(store)
        except Exception as exc:
            logger.exception("agent.workspace.session_summary_failed")
            if self.store is store:
                self.views.status_label.setText(
                    self.tr("Не удалось обновить сводку диалога: {error}").format(
                        error=exc
                    )
                )

    def _update_pending_stream_progress(self, request_id: str, text: str) -> None:
        normalized_request_id = str(request_id or "").strip()
        if not normalized_request_id:
            return
        pending = self._pending_stream_messages.get(normalized_request_id)
        if pending is None:
            return
        metadata = _mapping(pending.get("metadata"))
        metadata["streaming_state"] = str(text or "").strip()
        pending["metadata"] = metadata
        self._refresh_transcript_view()

    def _append_approval_decision(
        self,
        *,
        source_record: Mapping[str, Any],
        decision: str,
        request: ActionRequest,
        refresh_summary: bool = True,
    ) -> dict[str, Any]:
        context_payload = self._context_payload()
        normalized_decision = str(decision or "").strip() or "unknown"
        frame = _mapping(source_record.get("metadata")).get("history_frame")
        record = self.store.append_action_record(
            {
                "action_kind": request.kind,
                "title": _action_title(request.kind, self.runtime),
                "status": normalized_decision,
                "surface": str(context_payload.get("source") or "workspace"),
                "competence": str(
                    source_record.get("competence")
                    or context_payload.get("competence")
                    or "agent"
                ),
                "summary": _approval_summary(
                    normalized_decision, _action_title(request.kind, self.runtime)),
                "error_code": "",
                "metadata": {
                    "phase": "approval",
                    **({"history_frame": frame} if frame else {}),
                    "decision": normalized_decision,
                    "project_path": context_payload.get("project_path", ""),
                    "source_action_record_id": str(source_record.get("id") or ""),
                    "action_request": _action_request_payload(request),
                },
            }
        )
        self.store.append_timeline_event(
            kind="action_approval_decision",
            surface=str(context_payload.get("source") or "workspace"),
            competence=str(record.get("competence") or "agent"),
            role_used=str(record.get("competence") or "agent"),
            action_id=str(record.get("id") or ""),
            metadata={
                "source_action_record_id": str(source_record.get("id") or ""),
                "action_kind": request.kind,
                "decision": normalized_decision,
                **({"history_frame": frame} if frame else {}),
                "project_path": context_payload.get("project_path", ""),
            },
        )
        self._record_approval_decision_file(
            source_record=source_record,
            decision=normalized_decision,
            request=request,
            action_record=record,
        )
        if refresh_summary:
            self._write_session_summary()
        return record

    def _record_chat_turn_process_files(
        self,
        *,
        chat_result: AgentChatResult,
        pending: Mapping[str, Any],
        context_payload: Mapping[str, Any],
        user_message: Mapping[str, Any],
        agent_message: Mapping[str, Any],
        action_record: Mapping[str, Any] | None,
    ) -> None:
        compact_request = _mapping(pending.get("compact_request"))
        request_id = str(compact_request.get("request_id") or chat_result.request_id).strip()
        if not request_id:
            return
        try:
            self.store.publish_turn_documents(
                turn_id=f"chat_{request_id}",
                title=_chat_turn_title(user_message),
                summary=str(chat_result.answer or "").strip(),
                status=str(chat_result.status or "completed"),
                message_id=str(agent_message.get("id") or ""),
                action_id=str(_mapping(action_record).get("id") or ""),
                context_snapshot=dict(context_payload),
                action_plan={
                    "request": compact_request,
                    "chat_result": _compact_chat_result_payload(
                        chat_result.as_dict(),
                        message_id=str(agent_message.get("id") or ""),
                    ),
                },
                execution_events=(
                    {
                        "event": "chat_request_recorded",
                        "request_id": request_id,
                        "user_message_id": str(user_message.get("id") or ""),
                    },
                    {
                        "event": "agent_response_recorded",
                        "agent_message_id": str(agent_message.get("id") or ""),
                        "status": str(chat_result.status or ""),
                    },
                    {
                        "event": "action_recorded",
                        "action_record_id": str(_mapping(action_record).get("id") or ""),
                        "action_kind": str(
                            _mapping(action_record).get("action_kind") or ""
                        ),
                    },
                ),
                artifact_refs=_process_artifact_refs_from_chat_result(
                    chat_result,
                    action_record=action_record,
                ),
                metadata={
                    "phase": "chat_turn",
                    "request_id": request_id,
                    "agent_role": _mapping(pending.get("agent_role_payload")),
                    "context_snapshot_id": str(pending.get("context_snapshot_id") or ""),
                },
            )
        except Exception:
            logger.exception(
                "agent.workspace.turn_process_write_failed request_id=%s",
                request_id,
            )

    def _record_action_decision(
        self,
        *,
        phase: str,
        result: ActionResult,
        source_record: Mapping[str, Any],
        action_record: Mapping[str, Any],
        request: ActionRequest | None,
        store: AgentWorkspaceStore | None = None,
    ) -> None:
        store = self.store if store is None else store
        try:
            store.append_decision_record(
                title=_action_decision_title(phase, result.kind),
                decision=_action_result_answer(phase, result, _action_title(result.kind, self.runtime)),
                rationale=str(result.error_code or result.message or "").strip(),
                status=result.status.value,
                message_id=str(action_record.get("message_id") or ""),
                action_id=str(action_record.get("id") or ""),
                metadata={
                    "phase": phase,
                    "source_action_record_id": str(source_record.get("id") or ""),
                    "action_request": _action_request_payload(request),
                    "output_payload": _mapping(result.output_payload),
                },
            )
        except Exception:
            logger.exception(
                "agent.workspace.action_decision_write_failed phase=%s kind=%s",
                phase,
                result.kind,
            )

    def _record_approval_decision_file(
        self,
        *,
        source_record: Mapping[str, Any],
        decision: str,
        request: ActionRequest,
        action_record: Mapping[str, Any],
    ) -> None:
        try:
            self.store.append_decision_record(
                title=_action_decision_title("approval", request.kind),
                decision=_approval_summary(decision, _action_title(request.kind, self.runtime)),
                rationale="agent.confirmation_required",
                status=decision,
                message_id=str(action_record.get("message_id") or ""),
                action_id=str(action_record.get("id") or ""),
                metadata={
                    "phase": "approval",
                    "source_action_record_id": str(source_record.get("id") or ""),
                    "action_request": _action_request_payload(request),
                },
            )
        except Exception:
            logger.exception(
                "agent.workspace.approval_decision_write_failed decision=%s kind=%s",
                decision,
                request.kind,
            )


def create_attached_workspace(parent, *, runtime, context: AgentContextSnapshot,
                              mirror_project_history: bool = False) -> AgentWorkspaceWindow:
    """A fresh conversation and a private UI selection for an explicit attachment."""
    store = AgentWorkspaceStore(mirror_project_history=mirror_project_history)
    return AgentWorkspaceWindow(
        runtime=runtime, context=context, store=store, parent=parent,
        state_store=AgentWorkspaceStateStore(store.paths.session_dir / "workspace_state.json"),
    )


def open_agent_workspace(
    parent: QWidget,
    *,
    runtime: Any,
    initial_task: str = "",
    context: AgentContextSnapshot | None = None,
    submit_initial_task: bool = False,
    state_store: AgentWorkspaceStateStore | None = None,
) -> AgentWorkspaceWindow:
    window = getattr(parent, "ai_agent_workspace", None)
    if not isinstance(window, AgentWorkspaceWindow) or window.runtime is not runtime:
        window = shared_agent_workspace(parent, runtime=runtime, context=context, initial_task=initial_task,
                                        state_store=state_store)
    elif not window.open_context(context):
        initial_task = ""
    elif initial_task and not submit_initial_task:
        window.set_initial_task(initial_task)
    return show_agent_workspace(window, submit_text=initial_task if submit_initial_task else "")


def shared_agent_workspace(
    parent: QWidget,
    *,
    runtime: Any,
    context: AgentContextSnapshot | None = None,
    initial_task: str = "",
    state_store: AgentWorkspaceStateStore | None = None,
) -> AgentWorkspaceWindow:
    """Make the window «Агенты» of ``parent`` and leave it hidden."""
    window = AgentWorkspaceWindow(runtime=runtime, context=context, initial_task=initial_task,
                                  state_store=state_store, parent=parent)
    parent.ai_agent_workspace = window
    window.follow_place()
    return window


def show_agent_workspace(window: AgentWorkspaceWindow, *, submit_text: str = "") -> AgentWorkspaceWindow:
    window._compact_chat.restore(manual=True)
    if submit_text and window.has_live_task() and not window.queued_messages.available():
        window.keep_for_later(submit_text)  # Sending it would end the unfinished task.
    elif submit_text:
        window.submit_initial_task(submit_text)
    window.bring_to_person()
    return window
