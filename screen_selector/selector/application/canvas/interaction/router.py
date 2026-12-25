"""Route all workspace canvas gestures through one document controller."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QPointF, Qt, Signal

from screen_selector.selector.application.canvas.interaction.session import (
    CanvasGestureKind,
    CanvasInteractionSession,
    CanvasInteractionSwitchState,
)
from screen_selector.selector.application.canvas.interaction.document_interaction import (
    CanvasDocumentPointerEvent,
    CanvasPointerPhase,
)

logger = logging.getLogger(__name__)

__all__ = (
    "CanvasInteractionRouter",
    "CanvasGestureKind",
    "CanvasInteractionSession",
    "CanvasInteractionSwitchState",
)


class _MappedPointerEvent:
    """Preserve event semantics while expressing position in the active view."""

    def __init__(self, event: object, position: QPointF) -> None:
        self._event = event
        self._position = QPointF(position)

    def position(self) -> QPointF:
        return QPointF(self._position)

    def __getattr__(self, name: str):
        return getattr(self._event, name)


class CanvasInteractionRouter(QObject):
    """Enforce one gesture owner across all same-geometry canvas panes."""

    state_changed = Signal(object)
    interaction_rejected = Signal(str, str)
    temporal_overlay_clicked = Signal(str, object, str)
    component_evidence_overlay_clicked = Signal(str, object, str)

    def __init__(
        self,
        *,
        canvas_controller,
        workspace,
        active_view_binding,
        interaction_session: CanvasInteractionSession | None = None,
        main_window=None,
        view_transform=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._controller = canvas_controller
        self._workspace = workspace
        self._binding = active_view_binding
        self._main_window = main_window
        self._view_transform = view_transform
        self._attached_panes: set[str] = set()
        self._gesture_recipient = None
        self._gesture_recipient_lease_id = 0
        self._session = interaction_session or CanvasInteractionSession(
            canvas_controller=canvas_controller,
            workspace=workspace,
            active_view_binding=active_view_binding,
            image_analysis_provider=self._image_analysis,
            parent=self,
        )
        canvas_controller.interaction_session = self._session
        self._session.state_changed.connect(self._on_session_state_changed)
        self._session.interaction_rejected.connect(self.interaction_rejected.emit)
        self._connect_tool_gesture_lifecycle()

        canvas_controller.set_external_interaction_routing(True)
        pane_attached = getattr(workspace, "pane_attached", None)
        if pane_attached is None:
            pane_attached = workspace.pane_added
        pane_detached = getattr(workspace, "pane_detached", None)
        if pane_detached is None:
            pane_detached = workspace.pane_removed
        pane_attached.connect(self._attach_pane)
        pane_detached.connect(self._on_pane_removed)
        for pane in workspace.panes():
            self._attach_pane(pane)

    @property
    def active_pane_id(self) -> str:
        return self._session.active_pane_id

    @property
    def gesture_owner_pane_id(self) -> str | None:
        return self._session.gesture_owner_pane_id

    @property
    def interaction_revision(self) -> int:
        return self._session.interaction_revision

    @property
    def switch_state(self) -> str:
        return self._session.switch_state

    @property
    def gesture_kind(self) -> str:
        lease = self._session.gesture_lease
        return lease.kind.value if lease is not None else ""

    @property
    def interaction_session(self) -> CanvasInteractionSession:
        return self._session

    def cancel_active_gesture(self, *, reason: str) -> bool:
        return self._session.cancel_active_gesture(reason=reason)

    def _on_session_state_changed(self, state: object) -> None:
        if self._session.gesture_lease is None:
            self._clear_gesture_recipient()
        self.state_changed.emit(state)

    def _attach_pane(self, pane) -> None:
        pane_id = str(pane.pane_id)
        if pane_id in self._attached_panes:
            return
        self._attached_panes.add(pane_id)
        view = pane.canvas_view
        view.mouse_press_signal.connect(
            lambda event, pid=pane_id: self._route_press(pid, event)
        )
        view.frame_key_signal.connect(
            lambda event, pid=pane_id: self._route_frame_key(pid, event)
        )
        view.mouse_move_signal.connect(
            lambda event, pid=pane_id: self._route_move(pid, event)
        )
        view.mouse_release_signal.connect(
            lambda event, pid=pane_id: self._route_release(pid, event)
        )
        view.mouse_wheel_signal.connect(
            lambda event, pid=pane_id: self._route_wheel(pid, event)
        )
        view.canvas_double_click_signal.connect(
            lambda event, pid=pane_id: self._route_double_click(pid, event)
        )
        view.inspection_pointer_signal.connect(
            lambda event, pid=pane_id: self._route_inspection(pid, event)
        )
        view.mouse_leave_signal.connect(
            lambda pid=pane_id: self._route_inspection_leave(pid)
        )
        view.pan_delta_signal.connect(
            lambda delta, pid=pane_id: self._route_pan(pid, delta)
        )
        view.profile_line_started.connect(
            lambda position, pid=pane_id: self._route_profile_started(pid, position)
        )
        view.profile_line_changed.connect(
            lambda position, pid=pane_id: self._route_profile_changed(pid, position)
        )
        view.profile_line_finished.connect(
            lambda position, pid=pane_id: self._route_profile_finished(pid, position)
        )
        view.temporal_overlay_clicked.connect(
            lambda track_id, payload, pid=pane_id: self._route_temporal_overlay_click(
                pid, track_id, payload
            )
        )
        view.component_evidence_overlay_clicked.connect(
            lambda evidence_id, payload, pid=pane_id: (
                self.component_evidence_overlay_clicked.emit(
                    str(evidence_id or ""), payload, pid
                )
            )
        )
        activation_signal = getattr(view, "interaction_started", None)
        if activation_signal is not None:
            activation_signal.connect(
                lambda pid=pane_id: self._activate_for_pointer(pid)
            )
        focus_signal = getattr(view, "interaction_focus_lost", None)
        if focus_signal is not None:
            focus_signal.connect(lambda pid=pane_id: self._on_focus_lost(pid))

    def _activate_for_pointer(self, pane_id: str) -> bool:
        return self._activate(pane_id, reason="pointer_press")

    def _route_frame_key(self, pane_id: str, event) -> None:
        if self._activate(pane_id, reason="frame_key"):
            self._controller.handle_frame_key_event(event)

    def _activate(self, pane_id: str, *, reason: str) -> bool:
        return self._session.activate(pane_id, reason=reason)

    def _route_press(self, pane_id: str, event: object) -> None:
        if not self._activate(pane_id, reason="pointer_press"):
            return
        canonical_event = self._canonical_pointer_event(
            pane_id,
            event,
            CanvasPointerPhase.PRESS,
        )
        existing_lease = self._session.gesture_lease
        recipient = (
            self._gesture_recipient
            if existing_lease is not None
            else self._recipient_for_event(canonical_event)
        )
        lease = self._session.acquire_gesture(pane_id)
        if lease is None:
            return
        if existing_lease is None:
            self._freeze_gesture_recipient(recipient, lease.lease_id)
        try:
            if recipient is None:
                self._controller.handle_mouse_press(event)
            else:
                recipient.handle_canvas_pointer_event(canonical_event)
        except Exception:
            logger.exception(
                "Canvas pointer press handler failed: pane=%s lease=%s",
                pane_id,
                lease.lease_id,
            )
            self._cancel_failed_handler_lease(
                pane_id,
                lease.lease_id,
                reason="pointer_press_failed",
            )
            raise

    def _route_move(self, pane_id: str, event: object) -> None:
        pane = self._workspace.pane(pane_id)
        if pane is None or not self._session.can_activate(pane):
            return
        gesture_owner = self.gesture_owner_pane_id
        if gesture_owner is not None:
            if gesture_owner != pane_id or self.active_pane_id != pane_id:
                return
            recipient = self._gesture_recipient
            if recipient is None:
                self._controller.handle_mouse_move(event)
            else:
                recipient.handle_canvas_pointer_event(
                    self._canonical_pointer_event(
                        pane_id,
                        event,
                        CanvasPointerPhase.MOVE,
                    )
                )
            return
        # Hover is allowed from any compatible pane without silently changing
        # active-pane ownership.  Express its canonical point in the active
        # view's widget coordinates before invoking legacy event helpers.
        canonical_event = self._canonical_pointer_event(
            pane_id,
            event,
            CanvasPointerPhase.MOVE,
        )
        recipient = self._recipient_for_event(canonical_event)
        if recipient is None:
            self._controller.handle_mouse_move(
                self._event_mapped_to_active_view(pane, event)
            )
        else:
            recipient.handle_canvas_pointer_event(canonical_event)

    def _route_release(self, pane_id: str, event: object) -> None:
        if self.gesture_owner_pane_id != pane_id:
            return
        if self.active_pane_id != pane_id:
            return
        lease = self._session.gesture_lease
        recipient = self._gesture_recipient
        if recipient is None and event.button() != Qt.MouseButton.LeftButton:
            # Selector creation owns the left-button gesture. Releasing a
            # different button must not drop its lease before the real release.
            return
        try:
            if recipient is None:
                self._controller.handle_mouse_release(event)
            else:
                recipient.handle_canvas_pointer_event(
                    self._canonical_pointer_event(
                        pane_id,
                        event,
                        CanvasPointerPhase.RELEASE,
                    )
                )
        except Exception:
            logger.exception(
                "Canvas pointer release handler failed: pane=%s lease=%s",
                pane_id,
                getattr(lease, "lease_id", 0),
            )
            self._cancel_failed_handler_lease(
                pane_id,
                getattr(lease, "lease_id", 0),
                reason="pointer_release_failed",
            )
            raise
        self._session.complete_gesture_if_idle(pane_id)

    def _route_double_click(self, pane_id: str, event: object) -> None:
        if not self._activate(pane_id, reason="pointer_double_click"):
            return
        canonical_event = self._canonical_pointer_event(
            pane_id,
            event,
            CanvasPointerPhase.DOUBLE_CLICK,
        )
        recipient = self._recipient_for_event(canonical_event)
        lease = self._session.acquire_gesture(pane_id)
        if lease is None:
            return
        self._freeze_gesture_recipient(recipient, lease.lease_id)
        try:
            if recipient is None:
                self._controller.handle_mouse_double_click(event)
            else:
                recipient.handle_canvas_pointer_event(canonical_event)
        except Exception:
            logger.exception(
                "Canvas double-click handler failed: pane=%s lease=%s",
                pane_id,
                lease.lease_id,
            )
            self._cancel_failed_handler_lease(
                pane_id,
                lease.lease_id,
                reason="pointer_double_click_failed",
            )
            raise
        self._session.complete_gesture_if_idle(pane_id)

    def _route_wheel(self, pane_id: str, event: object) -> None:
        if self._activate(pane_id, reason="mouse_wheel"):
            self._controller.handle_mouse_wheel(event)

    def _route_pan(self, pane_id: str, delta: QPointF) -> None:
        if not self._activate(pane_id, reason="canvas_pan"):
            return
        panner = getattr(self._view_transform, "pan_by", None)
        if callable(panner):
            panner(delta)

    def _route_inspection(self, pane_id: str, event: object) -> None:
        if pane_id != self.active_pane_id:
            return
        pane = self._workspace.pane(pane_id)
        if pane is None or not self._session.can_activate(pane):
            return
        inspector = getattr(self._main_window, "_image_inspection_controller", None)
        handler = getattr(inspector, "handle_canvas_mouse_move", None)
        if callable(handler):
            handler(event)

    def _route_inspection_leave(self, pane_id: str) -> None:
        if pane_id != self.active_pane_id:
            return
        clear_hover = getattr(self._controller, "clear_pointer_hover", None)
        if callable(clear_hover):
            clear_hover()
        inspector = getattr(self._main_window, "_image_inspection_controller", None)
        handler = getattr(inspector, "handle_canvas_leave", None)
        if callable(handler):
            handler()

    def _route_profile_started(self, pane_id: str, position: QPointF) -> None:
        if not self._activate(pane_id, reason="profile_started"):
            return
        lease = self._session.acquire_gesture(
            pane_id,
            kind=CanvasGestureKind.PROFILE,
        )
        if lease is None:
            return
        handler = getattr(self._image_analysis(), "handle_profile_line_started", None)
        if not callable(handler):
            logger.warning(
                "Canvas profile gesture rejected because its consumer is missing: "
                "pane=%s",
                pane_id,
            )
            self._session.finish_gesture(
                pane_id,
                kind=CanvasGestureKind.PROFILE,
            )
            return
        try:
            handler(position)
        except Exception:
            logger.exception(
                "Canvas profile start handler failed: pane=%s lease=%s",
                pane_id,
                lease.lease_id,
            )
            self._cancel_failed_handler_lease(
                pane_id,
                lease.lease_id,
                reason="profile_start_failed",
            )
            raise

    def _route_profile_changed(self, pane_id: str, position: QPointF) -> None:
        if self.gesture_owner_pane_id != pane_id:
            return
        handler = getattr(self._image_analysis(), "handle_profile_line_changed", None)
        if not callable(handler):
            self._session.finish_gesture(
                pane_id,
                kind=CanvasGestureKind.PROFILE,
            )
            return
        try:
            handler(position)
        except Exception:
            logger.exception(
                "Canvas profile change handler failed: pane=%s",
                pane_id,
            )
            lease = self._session.gesture_lease
            self._cancel_failed_handler_lease(
                pane_id,
                getattr(lease, "lease_id", 0),
                reason="profile_change_failed",
            )
            raise

    def _route_profile_finished(self, pane_id: str, position: QPointF) -> None:
        if self.gesture_owner_pane_id != pane_id:
            return
        handler = getattr(self._image_analysis(), "handle_profile_line_finished", None)
        try:
            if callable(handler):
                handler(position)
        finally:
            self._session.finish_gesture(
                pane_id,
                kind=CanvasGestureKind.PROFILE,
            )

    def _route_temporal_overlay_click(
        self,
        pane_id: str,
        track_id: str,
        payload: object,
    ) -> None:
        if not self._activate(pane_id, reason="temporal_overlay_click"):
            return
        self.temporal_overlay_clicked.emit(str(track_id or ""), payload, pane_id)

    def _on_focus_lost(self, pane_id: str) -> None:
        self._session.handle_focus_lost(pane_id)

    def _on_pane_removed(self, pane_id: str) -> None:
        self._attached_panes.discard(str(pane_id))

    def _finalize_for_switch(self, *, reason: str) -> bool:
        return self._session.finalize_for_switch(reason=reason)

    def _gesture_pending(self) -> bool:
        return self._session.gesture_pending()

    def _connect_tool_gesture_lifecycle(self) -> None:
        for child_name in (
            "element_controller",
            "feature_controller",
            "edge_controller",
        ):
            child = getattr(self._controller, child_name, None)
            started = getattr(child, "interaction_gesture_started", None)
            finished = getattr(child, "interaction_gesture_finished", None)
            if started is not None:
                started.connect(self._on_tool_gesture_started)
            if finished is not None:
                finished.connect(self._on_tool_gesture_finished)

    def _on_tool_gesture_started(self, kind: str) -> None:
        pane_id = self.gesture_owner_pane_id or self.active_pane_id
        if pane_id:
            self._session.promote_gesture(pane_id, kind)

    def _on_tool_gesture_finished(self, kind: str) -> None:
        pane_id = self.gesture_owner_pane_id
        if pane_id:
            self._session.finish_gesture(pane_id, kind=kind)

    def _freeze_gesture_recipient(self, recipient, lease_id: int) -> None:
        self._gesture_recipient = recipient
        self._gesture_recipient_lease_id = int(lease_id)
        self._controller.begin_document_gesture(recipient)

    def _clear_gesture_recipient(self) -> None:
        if not self._gesture_recipient_lease_id:
            return
        self._gesture_recipient = None
        self._gesture_recipient_lease_id = 0
        self._controller.end_document_gesture()

    def _cancel_failed_handler_lease(
        self,
        pane_id: str,
        lease_id: int,
        *,
        reason: str,
    ) -> None:
        current = self._session.gesture_lease
        if (
            current is None
            or current.pane_id != str(pane_id or "")
            or current.lease_id != int(lease_id or 0)
        ):
            return
        if current.kind is CanvasGestureKind.POINTER:
            self._session.finish_gesture(
                pane_id,
                kind=CanvasGestureKind.POINTER,
            )
            return
        self._session.cancel_active_gesture(reason=reason)

    def _event_mapped_to_active_view(self, source_pane, event: object) -> object:
        active = self._workspace.pane(self.active_pane_id)
        if active is None or active is source_pane:
            return event
        canvas_point = source_pane.canvas_view.map_widget_to_canvas(event.position())
        target_position = active.canvas_view.map_canvas_to_widget(canvas_point)
        return _MappedPointerEvent(event, target_position)

    def _recipient_for_event(self, event: CanvasDocumentPointerEvent):
        handler = getattr(self._controller, "document_tool_handler", None)
        if handler is None:
            return None
        return handler if bool(handler.try_begin_canvas_pointer(event)) else None

    def _canonical_pointer_event(
        self,
        pane_id: str,
        event: object,
        phase: CanvasPointerPhase,
    ) -> CanvasDocumentPointerEvent:
        pane = self._workspace.pane(pane_id)
        if pane is None:
            raise RuntimeError(f"Canvas pane disappeared during gesture: {pane_id}")
        point = pane.canvas_view.map_widget_to_canvas(event.position())
        hub = getattr(self._controller, "projection_hub", None)
        return CanvasDocumentPointerEvent(
            phase=phase,
            pane_id=str(pane_id),
            canvas_x=float(point.x()),
            canvas_y=float(point.y()),
            button=self._enum_int(event.button()),
            buttons=self._enum_int(event.buttons()),
            modifiers=self._enum_int(event.modifiers()),
            source_revision=int(getattr(hub, "source_revision", 0)),
            context_revision=int(getattr(hub, "context_revision", 0)),
        )

    @staticmethod
    def _enum_int(value: object) -> int:
        return int(getattr(value, "value", value))

    def _image_analysis(self):
        return getattr(self._main_window, "image_analysis_controller", None)
