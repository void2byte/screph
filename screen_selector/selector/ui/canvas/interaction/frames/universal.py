"""Orchestrate shared selection, resize and relation gestures without changing mode."""

from PySide6.QtCore import Qt

from screen_selector.selector.ui.canvas.interaction.frames.hover import (
    set_hover_subject,
    update_pointer_hover,
)
from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
    cancel_resize,
    target_at_point,
)


def update_hover(controller, event, *, publish=True):
    target = None
    if controller.interaction_policy.create_over or controller.interaction_policy.sticky:
        controller._universal_resize_hover = None
        set_hover_subject(controller, None, publish=publish)
        controller._update_cursor_shape(controller.current_mouse_pos)
        return
    if (
        event.modifiers() == Qt.KeyboardModifier.NoModifier
        and not getattr(controller, "_universal_create_over", False)
    ):
        target = target_at_point(controller, controller.current_mouse_pos)
    controller._universal_resize_hover = target
    if target is not None:
        set_hover_subject(controller, target.subject, publish=publish)
    else:
        update_pointer_hover(controller, event, publish=publish)
    controller._update_cursor_shape(controller.current_mouse_pos)


def cancel_gesture(controller):
    """Also used at focus, pane, source and mode boundaries."""
    resized = cancel_resize(controller)
    edge = getattr(controller, "edge_controller", None)
    relation = bool(getattr(edge, "relation_pending", False))
    if relation:
        edge.reset_state()
    controller._universal_resize_hover = None
    if resized or relation:
        controller._update_cursor_shape(controller.current_mouse_pos)
        controller.update_view()
    return resized or relation
