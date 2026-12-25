"""Publish the same frame candidate for selection and relation previews."""

from PySide6.QtCore import Qt

from screen_selector.selector.ui.canvas.interaction.gesture_policy import effective_mode

from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.ui.canvas.interaction.frames.picking import (
    choose_at_point,
)


def set_hover_subject(controller, subject, *, publish=True):
    kind = subject.kind.value if subject is not None else ""
    element_id = subject.id if kind == "element" else None
    feature_id = subject.id if kind == "feature" else None
    if (controller.hover_element_id, controller.hover_feature_id) == (
        element_id,
        feature_id,
    ):
        return
    controller.hover_element_id = element_id
    controller.hover_feature_id = feature_id
    if publish:
        controller.update_view()


def update_pointer_hover(controller, event, *, publish=True):
    relation = effective_mode(controller) == InteractionMode.RELATION
    cycle = not relation and not event.modifiers() & (
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    )
    subject = choose_at_point(
        controller,
        controller.view.map_widget_to_canvas(event.position()),
        objects_only=relation or not cycle,
        cycle=cycle,
        remember=False,
    )
    set_hover_subject(controller, subject, publish=publish)
