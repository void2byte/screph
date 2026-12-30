"""Selector presentation state for the Agent workspace and its compact view."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.settings_access import AIAgentSettingsAccess
from ui_common.placement import free_place
from .compact_chat import AgentCompactChat, compact_response
from .compact_chat_host import code_focus_rect, code_presentation_host


class AgentCompactChatController(QObject):
    """Own visibility only; the workspace remains the sole task/worker owner."""

    def __init__(self, workspace) -> None:
        super().__init__(workspace)
        self.workspace = workspace
        self.overlay: AgentCompactChat | None = None
        self._owner: QWidget | None = None
        self._host: QWidget | None = None
        self._target = None
        self._compact = False
        self._origin = ""
        self._manual_full = False
        self._attention = False
        self._internal_show = False
        self._was_shown = True  # the window, before the compact chat took its place
        self._generation = 0
        self._task_id = ""
        self._presentation_generation: int | None = None
        self._job: dict = {}
        self._canvas_job_visible = False
        self._transparent = False
        self._response = ""
        self._streaming = False
        self._watch = QTimer(self)
        self._watch.setInterval(200)
        self._watch.timeout.connect(self._refresh)
        workspace.installEventFilter(self)
        self.destroyed.connect(self._destroy_overlay)
        waiter = workspace._delegated_execution.waiter
        waiter.started.connect(self.job_started)
        waiter.settled.connect(self.job_settled)

    @property
    def compact(self) -> bool:
        return self._compact

    @staticmethod
    def context_scope(context) -> tuple:
        return tuple(str(getattr(context, field, "") or "") for field in (
            "source", "competence", "project_path", "subject_type", "subject_id", "session_id",
        ))

    def _selector_owner(self) -> QWidget | None:
        context = self.workspace.context
        if str(getattr(context, "source", "")) not in {"selector", "cv", "capture"}:
            return None
        adapters = getattr(getattr(self.workspace.runtime, "action_router", None), "adapters", {})
        panel = getattr(adapters.get("cv"), "cv", None)
        canvas = getattr(adapters.get("selector_commands"), "canvas", None)
        view = getattr(canvas, "view", None)
        candidates = (getattr(panel, "mw", None), getattr(panel, "main_window", None),
                      view.window() if isinstance(view, QWidget) and isValid(view) else None,
                      self.workspace.owner)
        for owner in candidates:
            if isinstance(owner, QWidget) and isValid(owner) and owner is not self.workspace:
                return owner.window()
        return None

    def context_changed(self) -> None:
        self.dismiss(restore=True)
        # Invocation scope may advance through the same task (competence or
        # saved project). Only begin_task owns the user's full-chat choice.
        self._attention = False
        self.follow_owner()

    def follow_owner(self) -> None:
        owner = self._selector_owner()
        self._bind_owner(owner)
        self.workspace.views.offer_compact(owner is not None and not self.workspace.docked)

    def _bind_owner(self, owner: QWidget | None) -> None:
        if owner is self._owner:
            return
        self._destroy_overlay()
        if self._owner is not None and isValid(self._owner):
            self._owner.removeEventFilter(self)
            self._owner.destroyed.disconnect(self._owner_destroyed)
        self._owner = owner
        if owner is not None:
            owner.installEventFilter(self)
            owner.destroyed.connect(self._owner_destroyed)

    def _show_actions(self) -> bool:
        return AIAgentSettingsAccess(self.workspace.runtime.settings_manager).action_display_mode() != "quiet"

    def begin_task(self, task_id: str) -> None:
        """Reset task-local user choice; thinking alone never hides the chat."""
        if task_id != self._task_id:
            self._task_id = task_id
            self._manual_full = False
            self._attention = False
            self._presentation_generation = None
            self._job = {}
            self._canvas_job_visible = False
            self._schedule_idle_restore()

    @staticmethod
    def _job_identity(observation: Mapping) -> tuple:
        return observation.get("generation"), observation.get("task_id")

    def job_started(self, observation: Mapping) -> None:
        if str(observation.get("task_id") or "") != self.workspace._task_state.task_id:
            return
        self._generation += 1
        self._job = dict(observation)
        self._canvas_job_visible = False
        if self._code_job_active():
            self._compact_window(manual=False)

    def job_settled(self, observation: Mapping) -> None:
        if not self._job or self._job_identity(observation) != self._job_identity(self._job):
            return
        self._generation += 1
        self._job = {}
        self._canvas_job_visible = False
        if self._compact:
            self._refresh()
        self._schedule_idle_restore()

    def _code_job_active(self) -> bool:
        return self._job.get("kind") == "project.handoff_status"

    def _phase_active(self) -> bool:
        return (self._presentation_generation is not None or self._code_job_active()
                or self._canvas_job_visible)

    def presentation_finished(self, generation: int) -> None:
        if self._presentation_generation not in (None, generation):
            return
        self._presentation_generation = None
        self._generation += 1
        self._schedule_idle_restore()

    def _schedule_idle_restore(self) -> None:
        generation, task_id = self._generation, self._task_id
        # The presenter first queues its owner continuations. Release on the
        # next GUI turn so adjacent receipts/jobs keep one visible phase.
        QTimer.singleShot(0, self, lambda: self._restore_if_idle(generation, task_id))

    def _restore_if_idle(self, generation: int, task_id: str) -> None:
        if (generation != self._generation or task_id != self._task_id or self._phase_active()
                or self.workspace._action_presentation.active):
            return
        if self._compact and self._origin == "automatic":
            self.restore(manual=False)

    def put_away(self) -> bool:
        """The person has minimized or hidden the program: the chat must not come up over other programs."""
        owner = self._owner
        return bool(owner is not None and isValid(owner) and not self._code_job_active()
                    and (owner.isMinimized() or not owner.isVisible()))

    def compact_manually(self) -> None:
        self._compact_window(manual=True)

    def _compact_window(self, *, manual: bool) -> None:
        if self.workspace.docked:
            return  # In the panel the chat covers nothing.
        if self._attention or (not manual and (self._manual_full or not self._show_actions()
                                               or self.workspace.views.draft_pending())):
            return  # A message can be written while the agent works: the field must not vanish under the cursor.
        if not manual and conversation_coordinator().shown_elsewhere(self.workspace):
            return
        owner = self._selector_owner()
        if owner is None or not owner.isVisible():
            if not self._code_job_active() or owner is None:
                return
        self._bind_owner(owner)
        self._ensure_overlay()
        if self._target is None:
            self._target = self._default_target()
        if not self._place():
            if self._compact:
                self.restore(manual=False)
            return
        self._origin = "manual" if manual else (self._origin or "automatic")
        entering = not self._compact
        if entering:
            self._was_shown = self.workspace.isVisible()
        self._compact = True
        self.workspace.hide()
        if entering and self.workspace.connected_dialogue:
            self.workspace._refresh_transcript_view()
        self.overlay.set_response(self._response, streaming=self._streaming)
        if not self.put_away():
            self.overlay.show()
        self._refresh()
        if self._compact:
            self._watch.start()

    def _ensure_overlay(self) -> None:
        observation = self.workspace._delegated_execution.waiter.observation
        if not self._job or self._job_identity(observation) != self._job_identity(self._job):
            observation = self._job
        host = code_presentation_host(self._owner, observation) if self._code_job_active() else None
        host = host or self._owner
        if host is not self._host:
            if self._host is not None and self._host is not self._owner and isValid(self._host):
                self._host.removeEventFilter(self)
                self._host.destroyed.disconnect(self._host_destroyed)
            self._host = host
            if host is not None and host is not self._owner:
                host.installEventFilter(self)
                host.destroyed.connect(self._host_destroyed)
        if self.overlay is None or not isValid(self.overlay):
            self.overlay = AgentCompactChat(host)
            self.overlay.restore_requested.connect(self.restore_manually)
            self.overlay.stop_requested.connect(self.workspace.stop_by_person)
            self.overlay.closed.connect(self.restore_manually)
            self.overlay.transparency_changed.connect(self._set_transparent)
            self.overlay.set_transparent(self._transparent)
        topmost = self._code_job_active() and host is self._owner
        if (self.overlay.parentWidget() is not host
                or bool(self.overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) != topmost):
            flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                     | Qt.WindowType.WindowDoesNotAcceptFocus)
            if topmost:
                flags |= Qt.WindowType.WindowStaysOnTopHint
            self.overlay.setParent(host, flags)

    def _set_transparent(self, enabled: bool) -> None:
        self._transparent = bool(enabled)

    def _default_target(self):
        adapters = getattr(getattr(self.workspace.runtime, "action_router", None), "adapters", {})
        canvas = getattr(adapters.get("selector_commands"), "canvas", None)
        view = getattr(canvas, "view", None)
        return view if isinstance(view, QWidget) and isValid(view) else None

    def present_target(self, target, *, generation: int | None = None) -> None:
        """Observe the resolved owner target after its real receipt/reveal."""
        widget = target if isinstance(target, QWidget) else getattr(target, "widget", None)
        if not isinstance(widget, QWidget) or not isValid(widget):
            return
        owner = self._selector_owner()
        if owner is None or widget.window() is not owner:
            return
        self._generation += 1
        self._presentation_generation = (self.workspace._action_presentation._generation
                                         if generation is None else generation)
        if self._job and not self._code_job_active():
            self._canvas_job_visible = True
        self._target = target
        if self._compact:
            self._refresh()
        else:
            self._compact_window(manual=False)

    def _target_rect(self) -> QRect:
        target = self._target
        if target is None:
            return QRect()
        widget = target if isinstance(target, QWidget) else getattr(target, "widget", None)
        if not isinstance(widget, QWidget) or not isValid(widget):
            self._target = None
            return QRect()
        if isinstance(target, QWidget):
            return QRect(target.mapToGlobal(QPoint()), target.size())
        if callable(getattr(target, "is_alive", None)) and not target.is_alive():
            self._target = None
            return QRect()
        return target.rect().translated(self._owner.mapToGlobal(target.mapTo(self._owner, QPoint())))

    def _place(self) -> bool:
        owner, overlay = self._host, self.overlay
        if owner is None or overlay is None or not isValid(owner) or not isValid(overlay):
            return False
        screen = owner.screen()
        if screen is None:
            return False
        if self._code_job_active() and owner is not self._owner:
            avoid = code_focus_rect(owner, overlay)
        elif self._code_job_active() and self._presentation_generation is None:
            avoid = QRect()
        else:
            avoid = self._target_rect()
        geometry = free_place(screen.availableGeometry(), owner.frameGeometry(),
                              avoid, overlay.sizeHint(), overlay.minimumSizeHint())
        if geometry is None:
            overlay.hide()
            return False
        overlay.setGeometry(geometry)
        return True

    def update_messages(self, messages: Sequence[Mapping]) -> None:
        for message in reversed(messages):
            metadata = message.get("metadata") or {}
            if (message.get("role") != "assistant" or metadata.get("action_kind")
                    or not (metadata.get("chat_request_id") or message.get("kind") == "stream"
                            or metadata.get("code") == "agent.hint_consumed")):
                continue
            content = str(message.get("content") or "")
            self._response = compact_response(content)
            self._streaming = message.get("kind") == "stream"
            break
        else:
            self._response, self._streaming = "", False
        if self.overlay is not None and isValid(self.overlay):
            self.overlay.set_response(self._response, streaming=self._streaming)

    def require_attention(self, *, actions: bool = False) -> None:
        self._attention = True
        self.restore(manual=False)
        if self.workspace.docked:
            self.workspace.bring_to_person(activate=False)
        if actions:
            self.workspace.views.show_dialogue()  # with the decision over the field

    def task_state_changed(self) -> None:
        phase = self.workspace._task_state.phase
        if phase != "awaiting_confirmation":
            self._attention = False
        if phase in {"cancelled", "failed", "blocked"}:
            self.dismiss(restore=True)
        elif self._phase_active() and not self._compact:
            self._compact_window(manual=False)
        elif self._compact:
            self._refresh()

    def restore_manually(self) -> None:
        self.restore(manual=True, activate=True)
        self.workspace.focus_field()

    def restore(self, *, manual: bool, activate: bool = False) -> None:
        if self._compact and not manual and not self._attention and self.put_away():
            self._origin = "automatic"  # the return of the program brings the chat back
            return
        self._generation += 1
        if manual:
            self._manual_full = True
        was_compact = self._compact
        self._compact = False
        self._origin = ""
        self._watch.stop()
        if self.overlay is not None and isValid(self.overlay):
            self.overlay.hide()
        if was_compact and (manual or self._attention or self._was_shown):
            previous = self.workspace.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.workspace.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not activate)
            self._internal_show = True
            try:
                self.workspace.show()
            finally:
                self._internal_show = False
                self.workspace.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, previous)
        if activate:
            self.workspace.show()
            self.workspace.raise_()
            self.workspace.activateWindow()

    def dismiss(self, *, restore: bool) -> None:
        if restore:
            self.restore(manual=False)
        else:
            self._generation += 1
            self._compact = False
            self._origin = ""
            self._watch.stop()
        self._target = None
        self._presentation_generation = None
        self._job = {}
        self._canvas_job_visible = False
        self._destroy_overlay()

    def _destroy_overlay(self, *_args) -> None:
        if self._host is not None and self._host is not self._owner and isValid(self._host):
            self._host.removeEventFilter(self)
            self._host.destroyed.disconnect(self._host_destroyed)
        self._host = None
        overlay, self.overlay = self.overlay, None
        if overlay is not None and isValid(overlay):
            overlay.hide()
            overlay.deleteLater()

    def _refresh(self) -> None:
        if not self._compact:
            return
        if self._origin == "automatic" and not self._show_actions():
            self.restore(manual=False)
            return
        owner = self._owner
        if owner is None or not isValid(owner):
            self.dismiss(restore=False)
            return
        self._ensure_overlay()
        if self.overlay is not None and isValid(self.overlay):
            self.overlay.stop_button.setEnabled(self.workspace.is_chat_busy() or self.workspace._task_state.phase in {
                "running", "awaiting_confirmation", "awaiting_job", "ready_to_resume",
            })
            host = self._host
            if host is not None and host.isVisible() and not host.isMinimized():
                if self._place():
                    self.overlay.show()
                else:
                    # Keep Restore/Stop reachable when a target grows to fill
                    # all usable space. This changes visibility, not the task.
                    self.restore(manual=False)
            else:
                if self._code_job_active():
                    self.restore(manual=False)
                else:
                    self.overlay.hide()

    def apply_settings(self) -> None:
        self._refresh()
        if self._phase_active() and not self._compact:
            self._compact_window(manual=False)

    def retranslate_ui(self) -> None:
        if self.overlay is not None and isValid(self.overlay):
            self.overlay.retranslate_ui()
            self._refresh()

    def eventFilter(self, watched, event) -> bool:
        workspace = getattr(self, "workspace", None)
        # Native callbacks can outlive Python instance state during cyclic GC.
        if workspace is None:
            return False
        if watched is workspace:
            if event.type() == QEvent.Type.Show and self._compact and not self._internal_show:
                self.restore(manual=True)
            elif event.type() == QEvent.Type.Close:
                self.dismiss(restore=False)
            elif event.type() == QEvent.Type.LanguageChange:
                self.retranslate_ui()
        elif watched is self._owner:
            if event.type() == QEvent.Type.Close:
                QTimer.singleShot(0, self, self._after_owner_close)
            elif event.type() == QEvent.Type.Hide and self.overlay is not None:
                if self._code_job_active():
                    QTimer.singleShot(0, self, self._refresh)
                else:
                    self.overlay.hide()
            elif event.type() in {QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show,
                                  QEvent.Type.WindowStateChange}:
                if self._compact:
                    if event.type() in {QEvent.Type.Show, QEvent.Type.WindowStateChange}:
                        self._schedule_idle_restore()
                    QTimer.singleShot(0, self, self._refresh)
        elif watched is self._host and self._compact and event.type() in {
                QEvent.Type.Close, QEvent.Type.Hide, QEvent.Type.Show, QEvent.Type.Move,
                QEvent.Type.Resize, QEvent.Type.WindowStateChange}:
            QTimer.singleShot(0, self, self._refresh)
        return False

    def _host_destroyed(self, *_args) -> None:
        self._host = None
        self._destroy_overlay()
        if self._compact:
            QTimer.singleShot(0, self, self._refresh)

    def _after_owner_close(self) -> None:
        if self._owner is not None and isValid(self._owner) and not self._owner.isVisible():
            self.workspace.close()

    def _owner_destroyed(self, *_args) -> None:
        self._owner = None
        self.dismiss(restore=False)
        if isValid(self.workspace):
            self.workspace.close()
