"""CV-focused agent workspace shell."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import json
import logging
from dataclasses import replace
from hashlib import sha256
from collections import OrderedDict
from PySide6.QtCore import QCoreApplication
from typing import Any, Mapping

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ai_agent.contracts import ActionRequest, AgentContextSnapshot
from ai_agent.ui.workspace import AgentWorkspaceWindow, show_agent_workspace

logger = logging.getLogger(__name__)


class CVAgentWorkspaceWindow(AgentWorkspaceWindow):
    """Expanded Agent workspace with a CV-specific read-only context tab."""

    is_general = False

    def _proposal_reply_fallback(self):
        if getattr(self.runtime, "roi_target", None) is not None:
            return self.tr("Предложение обработки получено.")
        return super()._proposal_reply_fallback()

    @property
    def takes_own_picture(self):
        return getattr(self.runtime, "roi_target", None) is not None

    def with_own_picture(self, context_payload):
        """What a message asks consent for while the request at work still needs the present picture."""
        return {**context_payload, "agent_frame": {"artifact_refs": [self.runtime._roi_image.reference()]}}

    def _store_from_workspace_state(self, state):
        store = super()._store_from_workspace_state(state)
        if getattr(self.runtime, "roi_target", None) is not None and store.paths.session_json.exists():
            from ai_agent.conversations.roi_sessions import same_roi
            from ai_agent.chat.workspace_store import AgentWorkspaceStore
            meta = store.load_session_metadata()
            if meta.get("category") != "image_processing" or not same_roi(
                    meta.get("roi_target", {}), self.context.metadata.get("roi_target", {})):
                return AgentWorkspaceStore(sessions_root=store.sessions_root,
                    mirror_project_history=store.mirror_project_history)
        return store

    def _session_metadata(self, context=None):
        value = super()._session_metadata(context)
        target = getattr(self.runtime, "roi_target", None)
        if target is not None:
            value.update(category="image_processing", roi_target=dict(self.context.metadata.get("roi_target", {})))
        return value

    def stop_task(self):
        if getattr(self.runtime, "roi_target", None) is not None:
            self.runtime.roi_auto_apply_consent = None
        super().stop_task()
        adapter = getattr(self.runtime, "roi_adapter", None)
        if adapter is not None and adapter.request_id:
            adapter.cancel_owned_job(adapter.request_id)
        self._update_quick_status()

    def _on_chat_worker_finished(self, request_id):
        if getattr(self.runtime, "roi_target", None) is not None and not getattr(self, "_roi_closed", False):
            from .cv_turn_consent import apply_current_proposal
            apply_current_proposal(self)
        super()._on_chat_worker_finished(request_id)
        if getattr(self, "_roi_closed", False):
            return
        adapter = getattr(self.runtime, "roi_adapter", None)
        if (adapter is not None and adapter.request_id and not self.is_chat_busy()
                and self._task_state.phase not in {"awaiting_confirmation", "awaiting_job", "awaiting_user_input"}):
            if adapter.target.status(adapter.request_id).get("state") == "awaiting_description":
                adapter.cancel_owned_job(adapter.request_id)
        self._update_quick_status()

    def _update_quick_status(self):
        from .cv_quick_status import project_quick_status
        project_quick_status(self)

    def notify_scoped_action_review(self):
        if not getattr(self, "_quick_turn", False):
            return False
        self._update_quick_status()
        return True

    def submit_quick_roi(self):
        if self.has_live_task():
            if not self.is_chat_busy() and self._task_state.phase == "awaiting_confirmation":
                show_agent_workspace(self)  # The button answers with the card that waits for the person.
                self.views.show_dialogue()
            return
        self._quick_turn = True
        self._quick_submit = True
        try:
            self.submit_task_text("", input_channel="cv_quick")
        finally:
            self._quick_submit = False
            self.runtime.quick_image_intent = None
        self._update_quick_status()

    def _resolve_artifact_consent_for_turn(self, context_payload):
        if getattr(self, "_quick_submit", False):
            from ai_agent.chat.artifact_consent import inspect_workspace_artifact_consent
            intent = self.runtime.quick_image_intent
            frames = self.views.frame_attachment.frames
            state = inspect_workspace_artifact_consent(self.store,
                settings=self.runtime.settings, context_payload=context_payload)
            if (intent is not None and len(frames) == 1 and frames[0].reference() == intent
                    and context_payload.get("agent_frame", {}).get("artifact_refs") == [intent]
                    and state.workspace_artifact_ref_count == 0 and state.context_artifact_ref_count == 1
                    and not state.native_image_history):
                self.runtime.require_current_canvas_frame(frames[0])
                return inspect_workspace_artifact_consent(self.store, settings=self.runtime.settings,
                    context_payload=context_payload, artifact_consent_granted=True)
            if state.prompt_required:
                self.show()
                self.raise_()
                self.activateWindow()
        return super()._resolve_artifact_consent_for_turn(context_payload)

    def start_roi_dictation(self):
        return self.views.dictation is not None and self.views.dictation.start()

    def _conversation_switched(self, _session_id):
        self._quick_turn = False
        if getattr(self.runtime, "roi_target", None) is not None:
            self.runtime.roi_auto_apply_consent = None
        adapter = getattr(self.runtime, "roi_adapter", None)
        if adapter is not None and adapter.request_id:
            adapter.cancel_owned_job(adapter.request_id)
        self._update_quick_status()

    def _invocation_context_payload(self, context_payload):
        value = super()._invocation_context_payload(context_payload)
        if getattr(self.runtime, "roi_target", None) is not None:
            from ai_agent.adapters.cv_roi import ROI_ACTIONS
            value = replace(value, allowed_actions=tuple(sorted(ROI_ACTIONS | {"agent.request_user_input"})),
                policy_gates={**dict(value.policy_gates), "enforce_allowed_actions": True})
        return value

    def submit_task_text(self, text, *, input_channel="text"):
        target = getattr(self.runtime, "roi_target", None)
        if (input_channel not in {"continuation", "coordination"} and self.has_live_task()
                and self.queued_messages.available()):
            return super().submit_task_text(text, input_channel=input_channel)  # It waits; its request takes the picture.
        if target is not None and input_channel != "continuation":
            if self.is_chat_busy() or self._delegated_execution.waiter.active:
                self.views.status_label.setText(self.tr("Дождитесь завершения задачи этой рамки."))
                return False
            try:
                target.refresh()
                target.validate()
                self.views.frame_attachment.capture()
                if not self.views.frame_attachment.frames:
                    self.views.status_label.setText(self.tr("Не удалось прикрепить изображение исходной рамки. Проверьте разрешение на передачу изображений."))
                    return False
                metadata = dict(self.context.metadata)
                metadata.pop("project_references", None)
                if getattr(self, "_quick_submit", False):
                    from .cv_project_context import project_references
                    from .cv_turn_consent import enabled
                    metadata["project_references"] = project_references(self._roi_panel,
                        target, self.store, project_path=self.context.project_path,
                        expanded=enabled(self.runtime.settings_manager, "cv.agent.quick_project_context"))
                    self.runtime.quick_image_intent = self.views.frame_attachment.frames[0].reference()
                elif input_channel != "continuation":
                    self._quick_turn = False
                self.context = replace(self.context, metadata=metadata)
            except (ValueError, RuntimeError) as exc:
                self.views.status_label.setText(str(exc))
                return False
        started = super().submit_task_text(text, input_channel=input_channel)
        if target is not None and not self.is_chat_busy() and not self._delegated_execution.waiter.active:
            adapter = self.runtime.roi_adapter
            if (adapter.request_id and self._task_state.phase not in {"awaiting_confirmation", "awaiting_job", "awaiting_user_input"}
                    and target.status(adapter.request_id).get("state") == "awaiting_description"):
                adapter.cancel_owned_job(adapter.request_id)
        if target is not None and input_channel == "queue":
            self.views.frame_attachment.clear()
        return started

    def closeEvent(self, event):
        self._roi_closed = True
        if getattr(self.runtime, "roi_target", None) is not None:
            self.runtime.roi_auto_apply_consent = None
        super().closeEvent(event)
        target = getattr(self.runtime, "roi_target", None)
        if target is not None:
            from ai_agent.conversations.roi_sessions import unregister
            unregister(self)
            target.close()
            self.runtime._roi_image = None
        callback = getattr(self, "_roi_cache_close", None)
        if callback:
            callback()

    def _init_ui(self) -> None:
        super()._init_ui()
        self.cv_context_label = QLabel(self.views.tabs)
        self.cv_context_label.setWordWrap(True)
        self.cv_preview_view = QPlainTextEdit(self.views.tabs)
        self.cv_preview_view.setReadOnly(True)
        self.cv_refresh_btn = QPushButton(self.views.tabs)

        cv_tab = QWidget(self.views.tabs)
        layout = QVBoxLayout(cv_tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        button_row = QHBoxLayout()
        button_row.addWidget(self.cv_context_label, 1)
        button_row.addWidget(self.cv_refresh_btn)
        layout.addLayout(button_row)
        layout.addWidget(self.cv_preview_view, 1)
        self.views.tabs.addTab(cv_tab, "")

        self.cv_refresh_btn.clicked.connect(self.refresh_cv_context_panel)
        self.refresh_cv_context_panel()

    def retranslate_ui(self) -> None:
        super().retranslate_ui()
        self.setWindowTitle(self.tr("Агент обработки"))
        self.views.tabs.setTabText(self.views.tabs.count() - 1, self.tr("CV"))
        set_compact_icon(self.cv_refresh_btn, self.tr("Обновить контекст CV без запуска алгоритмов"), glyph="refresh")
        self._update_quick_status()

    def set_invocation_context(
        self,
        context: AgentContextSnapshot | None,
        *,
        _continuation: bool = False,
    ) -> None:
        super().set_invocation_context(context, _continuation=_continuation)
        if getattr(self.runtime, "roi_target", None) is not None:
            self.views.frame_attachment.sequence_action.setVisible(False)
            self.views.frame_attachment.sequence_button.hide()
        if hasattr(self, "cv_preview_view"):
            self.refresh_cv_context_panel()

    def refresh_cv_context_panel(self) -> None:
        context_payload = self._context_payload()
        self.cv_context_label.setText(
            self.tr("CV workspace: {source} / {subject}").format(
                source=context_payload.get("source") or "workspace",
                subject=context_payload.get("subject_id") or "cv_panel",
            )
        )
        payload = {
            "context": _compact_cv_context(context_payload),
            "preview": self._preview_current_cv_state(),
        }
        self.cv_preview_view.setPlainText(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        )

    def _preview_current_cv_state(self) -> dict[str, Any]:
        target = getattr(self.runtime, "roi_target", None)
        if target is not None:
            return {"target": dict(self.context.metadata.get("roi_target", {})), "status": "bound_to_original_roi"}
        if str(getattr(self.context, "competence", "") or "") != "cv":
            return {
                "status": "skipped",
                "code": "agent.cv.workspace_context_not_cv",
            }
        try:
            result = self.runtime.preview_action(
                ActionRequest(
                    kind="cv.explain_current_state",
                    context=self.context,
                )
            )
        except Exception as exc:
            logger.exception("agent.cv.workspace_preview_failed")
            return {
                "status": "failed",
                "code": "agent.cv.workspace_preview_failed",
                "message": str(exc),
            }
        payload = result.preview_payload or result.output_payload
        return {
            "status": result.status.value,
            "error_code": result.error_code,
            "message": result.message,
            "payload": dict(payload) if isinstance(payload, Mapping) else {},
        }


def open_cv_agent_workspace_window(
    parent: QWidget,
    *,
    runtime: Any,
    initial_task: str = "",
    context: AgentContextSnapshot | None = None,
    submit_initial_task: bool = False,
) -> CVAgentWorkspaceWindow:
    """Open the one CV diagnostics window. ROI chats and the general Agent window keep
    their own windows and dialogues: a dialogue open in two windows is refused."""
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore, default_workspace_state_path
    window = getattr(parent, "ai_agent_cv_diagnostics_workspace", None)
    if not isinstance(window, CVAgentWorkspaceWindow):
        window = CVAgentWorkspaceWindow(
            runtime=runtime,
            context=context,
            initial_task=initial_task,
            state_store=AgentWorkspaceStateStore(
                default_workspace_state_path().with_name("cv_diagnostics_workspace_state.json")),
            parent=parent,
        )
        setattr(parent, "ai_agent_cv_diagnostics_workspace", window)
    else:
        window.runtime = runtime
        if not window.open_context(context):
            initial_task = ""
        elif initial_task and not submit_initial_task:
            window.set_initial_task(initial_task)
    return show_agent_workspace(window, submit_text=initial_task if submit_initial_task else "")


def _compact_cv_context(context_payload: Mapping[str, Any]) -> dict[str, Any]:
    metadata = context_payload.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    cv_state = metadata.get("cv_state")
    cv_state = cv_state if isinstance(cv_state, Mapping) else {}
    return {
        "source": context_payload.get("source") or "",
        "competence": context_payload.get("competence") or "",
        "subject_id": context_payload.get("subject_id") or "",
        "project_path": context_payload.get("project_path") or "",
        "context_chips": list(metadata.get("context_chips") or []),
        "cv_state_keys": sorted(str(key) for key in cv_state.keys()),
    }


def _free_roi_chat_place(windows, *, limit=4):
    """Close idle ROI chats, the oldest first. A window may stay open, so each is asked once."""
    for window in tuple(windows.values()):
        if len(windows) < limit:
            break
        if not window.is_chat_busy() and not window._delegated_execution.waiter.active:
            window.close()
    return len(windows) < limit


def _dialogue_in_use(state):
    """A closed chat owns the dialogue of its ROI until its last request has stopped."""
    from ai_agent.chat.workspace_state import AgentWorkspaceStateError
    from ai_agent.chat.workspace_store import default_sessions_root
    from ai_agent.conversations.coordination import conversation_coordinator
    try:
        session_id = state.load().selected_session_id
    except AgentWorkspaceStateError:
        return False  # The new window reports the damaged file and starts a new dialogue.
    return bool(session_id and conversation_coordinator().owner_window(session_id, default_sessions_root()))


def _refusal(panel, target, text):
    """Say why the chat does not open under its button: a tooltip alone is easy to miss."""
    target.close()
    controls = getattr(panel, "processing_agent_controls", None)
    if controls is not None:
        controls.set_quick_status(text)
    return ValueError(text)


def open_roi_agent_workspace(parent, *, settings_manager, target, panel, initial_task="", submit=False, project_path="", quick=False):
    """One ordinary chat/task owner per ROI; persisted state stores navigation only."""
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore, default_workspace_state_path
    from ai_agent.ui.cv_roi_runtime import CVROIChatRuntime
    target.validate()
    identity = dict(target.identity)
    key = sha256((identity["project_key"] + "\0" + identity["element_uuid"]).encode()).hexdigest()
    windows = getattr(parent, "ai_agent_roi_workspaces", None)
    if windows is None:
        windows = OrderedDict()
        parent.ai_agent_roi_workspaces = windows
        parent.ai_agent_roi_drafts = {}
    drafts = parent.ai_agent_roi_drafts
    window = windows.get(key)
    if window is not None:
        try:
            window.runtime.roi_target.validate()
        except (ValueError, RuntimeError):
            window.close()
            window = None
    if window is not None:
        if target is not window.runtime.roi_target:
            target.close()
        windows.move_to_end(key)
    else:
        state = AgentWorkspaceStateStore(default_workspace_state_path().with_name("cv_roi_" + key + ".json"))
        if _dialogue_in_use(state):
            raise _refusal(panel, target, QCoreApplication.translate("CVROIChat", "Предыдущий запрос этой рамки ещё останавливается. Откройте чат снова, когда он завершится."))
        if not _free_roi_chat_place(windows):
            raise _refusal(panel, target, QCoreApplication.translate("CVROIChat", "Завершите одну из четырёх активных задач обработки перед открытием новой рамки."))
        runtime = CVROIChatRuntime(settings_manager=settings_manager, target=target)
        context = AgentContextSnapshot(source="cv", competence="cv", subject_type="element",
            subject_id=identity["element_id"], project_path=project_path,
            metadata={"cv_roi_chat": True, "roi_target": identity, "selected_element_ids": [identity["element_id"]],
                "roi_task_intent": "Inspect this original ROI and propose an appropriate supported CV operation and parameters. An image-only message requests the same assistance; do not invent a user goal. Use cv.roi.describe before proposing. Never modify another selected object."})
        window = CVAgentWorkspaceWindow(runtime=runtime, context=context, state_store=state, parent=parent)
        window._roi_panel = panel
        windows[key] = window
        from ai_agent.conversations.coordination import conversation_coordinator
        from ai_agent.conversations.roi_sessions import register
        def free_dialogue():
            # The closed window never returns: the next chat of this ROI continues its dialogue,
            # but only when nothing here can write to it: plugins may postpone the close, and
            # a cancelled request stops later.
            if window._controlled_window_closed and window._chat_execution.drained:
                conversation_coordinator().unregister(window)
                window._update_quick_status()
        def keep(words):
            # Unsent words wait for the next chat of this ROI.
            if key in windows:
                windows[key].views.task_edit.append_text(words)
            elif words:
                drafts[key] = "\n\n".join(filter(None, (drafts.get(key), words)))
        def forget():
            if windows.get(key) is window:
                windows.pop(key, None)
                keep(window.views.task_edit.toPlainText())
                if window.views.dictation is not None:
                    window.views.dictation.leave(keep)
            window._update_quick_status()
            free_dialogue()
        window._roi_cache_close = forget
        window._chat_execution.drain_changed.connect(free_dialogue)
        register(window)
        window.conversation_changed.connect(window._conversation_switched)
        window._save_workspace_state()
        window.views.frame_attachment.capture()
        window.views.frame_attachment.sequence_action.setVisible(False)
        window.views.frame_attachment.sequence_button.hide()
        window._sends_by_itself = False
        def remember(text):
            # Not a message of another agent, and not the repeated one that new regions send by themselves:
            # the person may have corrected it while the region was waiting.
            if not window._sends_by_itself and not getattr(window, "_coordination_managed", False):
                from screen_selector.cv.auto_tune.new_region_workflow import remember_sent_message
                remember_sent_message(panel, text)
        window.task_submitted.connect(remember)
        if getattr(getattr(panel, "mw", None), "ui_manager", None) is not None:
            window.views.add_dictation(panel.mw.ui_manager)
        window.views.task_edit.show_draft(drafts.pop(key, ""))
    parent.ai_agent_cv_workspace = window
    if initial_task and not submit:
        window.set_initial_task(initial_task)
    if quick:
        window.submit_quick_roi()
    else:
        window.show()
        window.raise_()
        window.activateWindow()
        if window._task_state.phase == "awaiting_confirmation":
            window.views.show_dialogue()
    if submit and not quick:
        window._sends_by_itself = True
        try:
            window.submit_initial_task(initial_task)
        finally:
            window._sends_by_itself = False
    window._update_quick_status()  # an earlier refusal leaves the line under the button
    return window
