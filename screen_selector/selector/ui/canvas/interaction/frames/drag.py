"""Promote a SELECT click to the shared translation gesture after Qt's threshold."""

from dataclasses import dataclass

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication

from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.ui.canvas.interaction.gesture_policy import effective_mode
from screen_selector.selector.application.authoring.geometry_transaction import (
    FrameGeometryTransaction,
)
from screen_selector.selector.ui.canvas.interaction.frames.translation import (
    participants,
)


@dataclass
class PendingSelectionDrag:
    widget_origin: QPointF
    session: FrameGeometryTransaction
    subjects: tuple
    active_subject: object


def arm_selection_drag(controller, event, previous_selection):
    subject = controller.selection_subject
    if (
        event.modifiers() != Qt.KeyboardModifier.NoModifier
        or subject.kind.value not in {"element", "feature"}
    ):
        return
    subjects = previous_selection if subject in previous_selection else (subject,)
    selected = {
        "element_ids": [item.id for item in subjects if item.kind.value == "element"],
        "feature_ids": [item.id for item in subjects if item.kind.value == "feature"],
    }
    element_ids, feature_ids = participants(controller, selected=selected)
    if any(key not in controller.elements_cache for key in element_ids) or any(
        key not in controller.features_cache for key in feature_ids
    ):
        return
    controller._selection_drag = PendingSelectionDrag(
        QPointF(event.position()),
        FrameGeometryTransaction(
            controller.frame_document,
            (controller.current_mouse_pos.x(), controller.current_mouse_pos.y()),
            element_ids,
            feature_ids,
        ),
        tuple(subjects) if subject in previous_selection else (),
        subject,
    )


def promote_selection_drag(controller, event) -> bool:
    pending = controller._selection_drag
    if pending is None:
        return False
    session = pending.session
    if (
        effective_mode(controller) not in {InteractionMode.SELECT, InteractionMode.UNIVERSAL}
        or controller.selection_subject != pending.active_subject
        or not event.buttons() & Qt.MouseButton.LeftButton
        or event.modifiers() & Qt.KeyboardModifier.ControlModifier
        or not session.current()
    ):
        controller._selection_drag = None
        return False
    distance = (event.position() - pending.widget_origin).manhattanLength()
    if distance < QApplication.startDragDistance():
        return True
    controller._selection_drag = None
    controller.finalize_pending_geometry_edit(trigger="select_drag")
    if not session.current() or not session.allowed():
        return True
    # A plain click still clears the group immediately. Only an actual drag of
    # a member restores the press-time group for its shared preview and undo.
    if pending.subjects:
        controller.set_selection_set(subjects=pending.subjects, reason="select_drag")
    if session.current():
        controller._subject_pick_cycle = None
        controller._selection_translation = session
        controller._update_cursor_shape(controller.current_mouse_pos)
    return True
