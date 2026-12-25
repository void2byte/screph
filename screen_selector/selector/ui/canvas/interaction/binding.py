"""Bind Qt input and document-tool recipients without owning workspace leases.

CanvasInteractionSession remains the authority for pane/gesture transitions.
This adapter owns only the connected widget and the recipient frozen by that
session. Embedded single-pane canvases use the same callbacks directly.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Callable, Protocol

logger = logging.getLogger(__name__)


class DocumentTool(Protocol):
    def try_begin_canvas_pointer(self, event): ...
    def handle_canvas_pointer_event(self, event): ...
    def cancel_canvas_interaction(self, reason: str) -> bool: ...


@dataclass(frozen=True)
class CanvasInputCallbacks:
    press: Callable
    move: Callable
    release: Callable
    wheel: Callable
    double_click: Callable
    key: Callable
    focus_lost: Callable
    leave: Callable

    def connections(self):
        return (
            ("mouse_press_signal", self.press),
            ("mouse_move_signal", self.move),
            ("mouse_release_signal", self.release),
            ("mouse_wheel_signal", self.wheel),
            ("canvas_double_click_signal", self.double_click),
            ("frame_key_signal", self.key),
            ("interaction_focus_lost", self.focus_lost),
            ("mouse_leave_signal", self.leave),
        )


class CanvasInputBinding:
    def __init__(
        self,
        *,
        primary_view,
        callbacks: CanvasInputCallbacks,
        activate_children: Callable[[object], None],
        finalize_authoring: Callable[[str], bool],
        session: Callable[[], object | None],
        tool_changed: Callable,
        gesture_started: Callable,
    ):
        self.primary_view = primary_view
        self.view = primary_view
        self.context = None
        self._callbacks = callbacks
        self._activate_children = activate_children
        self._finalize_authoring = finalize_authoring
        self._session = session
        self._tool_changed = tool_changed
        self._gesture_started = gesture_started
        self._connected_view = None
        self._external_routing = False
        self.tool: DocumentTool | None = None
        self._gesture_active = False
        self._recipient: DocumentTool | None = None

    def connect(self):
        if self._external_routing or self._connected_view is self.primary_view:
            return
        self.disconnect()
        for name, callback in self._callbacks.connections():
            getattr(self.primary_view, name).connect(callback)
        self._connected_view = self.primary_view

    def disconnect(self):
        if self._connected_view is None:
            return
        for name, callback in self._callbacks.connections():
            try:
                getattr(self._connected_view, name).disconnect(callback)
            except (RuntimeError, TypeError):
                # Qt may already have destroyed/disconnected the widget.
                pass
        self._connected_view = None

    def set_external_routing(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self._external_routing:
            return
        self._external_routing = enabled
        self.disconnect() if enabled else self.connect()

    def activate(self, context: object) -> bool:
        view = getattr(context, "view", None)
        if view is None:
            return False
        self.view.frame_action_hint.hide()
        self.view.frame_relation_handle.hide()
        self.view.cursor_action_hint.dismiss()
        self.view._input_adapter.contour_keyboard_enabled = False
        self.view = view
        self.context = context
        self._activate_children(view)
        return True

    def finalize(self, trigger: str) -> bool:
        if self._gesture_active and self._recipient is not None:
            try:
                return bool(self._recipient.cancel_canvas_interaction(trigger))
            except Exception:
                logger.exception("Canvas document tool failed to cancel its gesture")
                return False
        return self._finalize_authoring(trigger)

    def set_tool(self, handler: DocumentTool | None):
        if handler is not None:
            for name in (
                "try_begin_canvas_pointer",
                "handle_canvas_pointer_event",
                "cancel_canvas_interaction",
            ):
                if not callable(getattr(handler, name, None)):
                    raise TypeError(f"Canvas document tool must implement {name}()")
        if self.tool is handler:
            return
        session = self._session()
        if session is not None and session.gesture_pending():
            if not session.finalize_for_switch(reason="document_tool_changed"):
                raise RuntimeError("Active Canvas gesture could not be finalized")
        elif self.tool is not None:
            if not self.tool.cancel_canvas_interaction("document_tool_changed"):
                raise RuntimeError("Canvas document tool rejected deactivation")
        self.tool = handler
        self._tool_changed(handler)

    def begin_gesture(self, recipient: DocumentTool | None):
        if self._gesture_active:
            raise RuntimeError("Canvas document gesture already has a recipient")
        self._gesture_active = True
        self._recipient = recipient
        self._gesture_started(recipient)

    def end_gesture(self):
        self._gesture_active = False
        self._recipient = None

    @property
    def gesture_active(self) -> bool:
        return self._gesture_active
