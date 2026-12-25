"""Canvas gestures over the existing authoring owners.

Only transient input lives here. The selected tool, creation specification,
selection and document remain owned by their existing controllers.
"""

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.creation_tools import (
    ALL_CREATION_INTERACTION_MODES, creation_spec_for_mode,
)
from screen_selector.shared.enums import InteractionMode
from ui_common.keyboard_keys import command_key


@dataclass(frozen=True)
class PointerSnapshot:
    """Copy values, never retain a Qt event beyond its delivery."""

    point: QPointF
    global_point: QPointF
    pointer_button: object
    pointer_buttons: object
    key_modifiers: object

    @classmethod
    def from_event(cls, event, *, modifiers=None, buttons=None):
        global_position = getattr(event, "globalPosition", event.position)
        return cls(
            QPointF(event.position()), QPointF(global_position()), event.button(),
            event.buttons() if buttons is None else buttons,
            event.modifiers() if modifiers is None else modifiers,
        )

    def position(self):
        return self.point

    def globalPosition(self):
        return self.global_point

    def button(self):
        return self.pointer_button

    def buttons(self):
        return self.pointer_buttons

    def modifiers(self):
        return self.key_modifiers

    def accept(self):
        pass


def effective_mode(controller):
    policy = getattr(controller, "interaction_policy", None)
    return policy.effective_mode if policy is not None else controller.mode


def uses_resize_handles(controller):
    """The universal and the resize tools edit a frame by its handles."""
    return effective_mode(controller) in {InteractionMode.UNIVERSAL, InteractionMode.RESIZE}


class CanvasInteractionPolicy:
    def __init__(self, controller):
        self.controller = controller
        # Experimental option of the universal tool: a released click starts a
        # shape, a drag edits. Chosen by the user; reset() keeps it.
        self.click_create = False
        self.reset()

    def reset(self):
        self.keys = set()
        self.modifiers = Qt.KeyboardModifier.NoModifier
        self.gesture_mode = None
        self.gesture_override = None
        self.pending = None
        self.gesture_origin = ""
        self.sticky = False
        self.finish_sticky_on_release = False
        self.replaying_press = False
        self.pan_point = None

    @property
    def effective_mode(self):
        if getattr(getattr(self.controller, "edge_controller", None), "relation_pending", False):
            return InteractionMode.UNIVERSAL
        if self.gesture_mode is not None:
            return self.gesture_mode
        return self.controller.mode

    def override(self):
        if self.gesture_override is not None:
            return self.gesture_override
        mode = self.controller.mode
        if mode not in ALL_CREATION_INTERACTION_MODES | {
            InteractionMode.UNIVERSAL, InteractionMode.SELECT,
        }:
            return ""
        if self.modifiers & (
            Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
            | Qt.KeyboardModifier.ControlModifier
        ):
            return ""
        return "create" if Qt.Key.Key_C in self.keys else ""

    @property
    def create_over(self):
        return self.override() == "create" or self.controller._universal_create_over

    @property
    def allow_background_create(self):
        return self.controller.mode == InteractionMode.UNIVERSAL and self.gesture_origin != "click_create"

    def set_click_create(self, enabled):
        """Switch the click-to-create option; the active tool does not change."""
        enabled = bool(enabled)
        if enabled == self.click_create:
            return True
        if not self.controller.can_switch_tool():
            return False
        self.reset()
        self.click_create = enabled
        self.controller.clear_pointer_hover()
        self.controller._update_cursor_shape(self.controller.current_mouse_pos)
        self.controller.update_view()
        return True

    def routed_modifiers(self, modifiers=None):
        modifiers = self.modifiers if modifiers is None else modifiers
        if self.click_create and modifiers & Qt.KeyboardModifier.AltModifier:
            # Alt+click selects where a plain click would start a shape.
            modifiers &= ~Qt.KeyboardModifier.AltModifier
        return modifiers

    def pointer_event(self, event):
        return PointerSnapshot.from_event(event, modifiers=self.routed_modifiers(event.modifiers()))

    def mouse_press(self, event):
        from . import events, universal_creation

        self.settle()
        self.modifiers = event.modifiers()
        if event.button() == Qt.MouseButton.LeftButton and self.effective_mode == InteractionMode.NAVIGATE:
            self.begin_pan(event)
            return
        if event.button() == Qt.MouseButton.RightButton and (
            self.pending is not None or universal_creation.active_mode(self.controller) is not None
        ):
            self.controller.cancel_region_draft()
            self.reset()
            self.controller.update_view()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if universal_creation.active_mode(self.controller) is None:
                override = self.override()
                mode = self.effective_mode
                self.gesture_override = override
                self.gesture_mode = mode
                self.gesture_origin = ""
            self.original_modifiers = event.modifiers()
        events.handle_mouse_press(self.controller, self.pointer_event(event))

    def claim_press(self, event):
        """Called after layer/CV preflight and before selection/resize."""
        from . import universal_creation

        controller = self.controller
        mode = universal_creation.active_mode(controller)
        if mode is not None:
            spec = creation_spec_for_mode(mode)
            if self.sticky and spec.shape in {"rect", "ellipse", "path"}:
                # Keep the workspace lease until the physical release. Finishing
                # it on press would make the router drop that release entirely.
                self.finish_sticky_on_release = True
                return True
            return universal_creation.start(controller, event)
        if self.create_over:
            spec = creation_spec_for_mode(controller.mode) or controller._universal_creation_spec
            universal_creation.start(controller, event, spec=spec)
            # A blocked explicit create gesture must not fall through to editing
            # an existing object on a different visible layer.
            return True
        if self.replaying_press:
            return False
        if self.effective_mode not in {InteractionMode.SELECT, InteractionMode.UNIVERSAL}:
            return False
        if event.modifiers() == Qt.KeyboardModifier.ShiftModifier:
            self.pending = ("marquee", PointerSnapshot.from_event(event))
            return True
        if (
            self.click_create
            and controller.mode == InteractionMode.UNIVERSAL
            and self.original_modifiers == Qt.KeyboardModifier.NoModifier
        ):
            self.pending = ("click_create", PointerSnapshot.from_event(event))
            self.gesture_origin = "click_create"
            return True
        return False

    def begin_pan(self, event):
        self.pan_point = QPointF(event.globalPosition())
        self.controller._update_cursor_shape(self.controller.current_mouse_pos)
        self.controller.update_view()

    def finish_pointer_lease(self):
        session = self.controller.interaction_session
        if session is not None:
            # Notify the router too, so its frozen recipient is released. A
            # persistent region draft has a different kind and is not affected.
            session.finish_gesture(session.active_pane_id, kind="pointer")

    def mouse_move(self, event):
        from . import events

        self.modifiers = event.modifiers()
        controller = self.controller
        if self.pan_point is not None:
            if not event.buttons() & Qt.MouseButton.LeftButton:
                self.pan_point = None
                self.finish_pointer_lease()
                controller._update_cursor_shape(controller.current_mouse_pos)
                controller.update_view()
                return
            point = QPointF(event.globalPosition())
            controller.view.pan_delta_signal.emit(point - self.pan_point)
            self.pan_point = point
            controller._update_cursor_shape(controller.current_mouse_pos)
            return
        if self.pending is not None:
            kind, press = self.pending
            distance = (event.position() - press.position()).manhattanLength()
            if distance < QApplication.startDragDistance():
                return
            if not event.buttons() & Qt.MouseButton.LeftButton:
                return
            self.pending = None
            if kind == "marquee":
                controller.begin_object_marquee(
                    controller.view.map_widget_to_canvas(press.position()), press.modifiers()
                )
            else:
                self.replaying_press = True
                try:
                    events.handle_mouse_press(controller, press)
                finally:
                    self.replaying_press = False
        routed = self.pointer_event(event)
        if self.sticky:
            routed = PointerSnapshot.from_event(routed, buttons=Qt.MouseButton.LeftButton)
        events.handle_mouse_move(controller, routed)

    def mouse_release(self, event):
        from . import events, universal_creation

        if event.button() != Qt.MouseButton.LeftButton:
            return
        controller = self.controller
        if self.pan_point is not None:
            self.pan_point = None
            self.gesture_mode = None
            self.gesture_override = None
            controller._update_cursor_shape(controller.current_mouse_pos)
            controller.update_view()
            return
        refresh = bool(self.gesture_override) or self.sticky or self.pending is not None
        if self.finish_sticky_on_release:
            self.finish_sticky_on_release = False
            universal_creation.release(controller, self.pointer_event(event))
            self.sticky = universal_creation.active_mode(controller) is not None
        elif self.pending is not None:
            kind, press = self.pending
            self.pending = None
            if kind == "click_create":
                universal_creation.start(controller, press)
                self.sticky = universal_creation.active_mode(controller) is not None
                session = controller.interaction_session
                if self.sticky and session is not None:
                    session.promote_gesture(session.active_pane_id, "region_draft")
                controller.update_view()
            else:
                self.replaying_press = True
                try:
                    events.handle_mouse_press(controller, press)
                    events.handle_mouse_release(controller, self.pointer_event(event))
                finally:
                    self.replaying_press = False
        elif not self.sticky:
            events.handle_mouse_release(controller, self.pointer_event(event))
        if universal_creation.active_mode(controller) is None:
            self.gesture_mode = None
            self.gesture_override = None
            self.gesture_origin = ""
            self.sticky = False
        self.modifiers = event.modifiers()
        controller._update_cursor_shape(controller.current_mouse_pos)
        if refresh:
            controller.update_view()

    def handle_key(self, event):
        key = command_key(event)
        event_type = event.type()
        override_keys = {Qt.Key.Key_Control, Qt.Key.Key_C}
        preview_keys = {Qt.Key.Key_Shift}
        if self.click_create:
            preview_keys.add(Qt.Key.Key_Alt)
        if key in preview_keys and event_type in {QEvent.Type.KeyPress, QEvent.Type.KeyRelease}:
            if not event.isAutoRepeat():
                flag = Qt.KeyboardModifier.ShiftModifier if key == Qt.Key.Key_Shift else Qt.KeyboardModifier.AltModifier
                self.modifiers = event.modifiers()
                self.modifiers = self.modifiers | flag if event_type == QEvent.Type.KeyPress else self.modifiers & ~flag
                self.refresh_hover()
            event.accept()
            return True
        if event_type == QEvent.Type.ShortcutOverride:
            if key in override_keys and not event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
            ):
                event.accept()
                return True
            return False
        if event_type == QEvent.Type.KeyRelease:
            if key not in override_keys:
                return False
            if not event.isAutoRepeat():
                self.keys.discard(key)
                self.modifiers = event.modifiers()
                if key == Qt.Key.Key_Control:
                    self.modifiers &= ~Qt.KeyboardModifier.ControlModifier
                self.refresh_hover()
            event.accept()
            return True
        if key in override_keys and not event.modifiers() & (
            Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier
        ) and (key == Qt.Key.Key_Control or not event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.keys.add(key)
            self.modifiers = event.modifiers()
            if key == Qt.Key.Key_Control:
                self.modifiers |= Qt.KeyboardModifier.ControlModifier
            self.refresh_hover()
            event.accept()
            return True
        if key == Qt.Key.Key_Escape and (self.pending is not None or self.pan_point is not None):
            self.reset()
            self.finish_pointer_lease()
            self.refresh_hover()
            event.accept()
            return True
        if key == Qt.Key.Key_Escape and self.sticky:
            self.controller.cancel_region_draft()
            self.reset()
            self.controller._universal_creation_mode = None
            self.controller.update_view()
            event.accept()
            return True
        if self.sticky and key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            from . import universal_creation

            mode = universal_creation.active_mode(self.controller)
            spec = creation_spec_for_mode(mode)
            if spec is not None and spec.shape in {"rect", "ellipse", "path"}:
                pos = self.controller.view.map_canvas_to_widget(self.controller.current_mouse_pos)
                self.mouse_release_for_sticky(pos)
                event.accept()
                return True
        if key in {Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight} and not self.busy():
            from .frames.picking import cycle_hover_candidate

            cycle_hover_candidate(self.controller, -1 if key == Qt.Key.Key_BracketLeft else 1)
            event.accept()
            return True
        return False

    def mouse_double_click(self, event):
        from . import events, universal_creation

        spec = creation_spec_for_mode(universal_creation.active_mode(self.controller))
        if self.sticky and spec is not None and spec.shape in {"rect", "ellipse", "path"}:
            self.finish_sticky_on_release = True
        else:
            events.handle_mouse_double_click(self.controller, event)
            self.settle()

    def mouse_release_for_sticky(self, pos):
        from . import universal_creation

        event = PointerSnapshot(
            QPointF(pos), QPointF(pos), Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        )
        universal_creation.release(self.controller, event)
        if universal_creation.active_mode(self.controller) is None:
            self.sticky = False
            self.gesture_mode = None
            self.gesture_override = None
        self.controller.update_view()

    def busy(self):
        controller = self.controller
        return self.pending is not None or self.pan_point is not None or any(
            getattr(child, "region_draft", None) is not None
            for child in (controller.element_controller, controller.feature_controller)
        ) or any(getattr(controller, name, None) is not None for name in (
            "_selection_drag", "_selection_translation", "_universal_resize_target", "_object_marquee_session",
        )) or controller.edge_controller.relation_pending

    def settle(self):
        """Clear a completed keyboard/contour gesture without losing held keys."""
        from .universal_creation import active_mode

        if not self.busy():
            active_mode(self.controller)
            self.gesture_mode = None
            self.gesture_override = None
            self.gesture_origin = ""
            self.sticky = False
            self.finish_sticky_on_release = False

    def refresh_hover(self):
        if self.busy():
            return
        controller = self.controller
        controller._universal_resize_hover = None
        pos = controller.view.map_canvas_to_widget(controller.current_mouse_pos)
        event = PointerSnapshot(
            QPointF(pos), QPointF(pos), Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton, self.modifiers,
        )
        from .events import _update_element_hover

        _update_element_hover(controller, self.pointer_event(event))
        controller._update_cursor_shape(controller.current_mouse_pos)
        controller.update_view()
