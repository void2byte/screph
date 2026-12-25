from __future__ import annotations

import logging

from PySide6.QtCore import QPointF, Qt

from screen_selector.selector.application.creation_tools import (
    ALL_CREATION_INTERACTION_MODES,
    creation_spec_for_mode,
)
from screen_selector.selector.ui.canvas.interaction.gesture_policy import effective_mode, uses_resize_handles

from screen_selector.shared.enums import InteractionMode, ResizeHandleType

logger = logging.getLogger(__name__)


def update_cursor_shape(controller, mouse_pos: QPointF) -> None:
    """All frame kinds use the same hover target and resize cursor."""
    from screen_selector.selector.ui.canvas.interaction.frames.picking import (
        choose_at_point,
    )
    from screen_selector.selector.ui.authoring.frames.contour import vertex_owner
    from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
        frame_geometry,
    )

    cursor = Qt.CursorShape.ArrowCursor
    policy = controller.interaction_policy
    mode = effective_mode(controller)
    spec = creation_spec_for_mode(controller._universal_creation_mode or mode) or controller._universal_creation_spec
    from .universal_creation import creation_available

    wants_creation = policy.create_over or controller._universal_creation_mode is not None or mode in ALL_CREATION_INTERACTION_MODES or (
        policy.click_create and controller.mode == InteractionMode.UNIVERSAL
        and policy.modifiers == Qt.KeyboardModifier.NoModifier and not policy.busy()
    )
    if wants_creation and not creation_available(controller, spec):
        cursor = Qt.CursorShape.ForbiddenCursor
    elif controller.interaction_policy.create_over or controller._universal_creation_mode is not None:
        cursor = Qt.CursorShape.CrossCursor
    elif policy.pan_point is not None:
        cursor = Qt.CursorShape.ClosedHandCursor
    elif mode == InteractionMode.NAVIGATE:
        cursor = Qt.CursorShape.OpenHandCursor
    elif controller._selection_translation is not None:
        cursor = Qt.CursorShape.ClosedHandCursor
    elif controller.object_marquee_active:
        cursor = Qt.CursorShape.CrossCursor
    elif controller.interaction_policy.pending is not None:
        cursor = Qt.CursorShape.CrossCursor
    elif not controller.interaction_policy.busy() and effective_mode(controller) in {InteractionMode.SELECT, InteractionMode.UNIVERSAL} and (
        controller.interaction_policy.routed_modifiers() == Qt.KeyboardModifier.ShiftModifier
    ):
        cursor = Qt.CursorShape.CrossCursor
    elif not controller.interaction_policy.busy() and controller.interaction_policy.click_create and (
        controller.mode == InteractionMode.UNIVERSAL
        and controller.interaction_policy.modifiers == Qt.KeyboardModifier.NoModifier
    ):
        cursor = Qt.CursorShape.CrossCursor
    elif not controller.interaction_policy.busy() and effective_mode(controller) in {InteractionMode.SELECT, InteractionMode.UNIVERSAL} and controller.interaction_policy.modifiers & Qt.KeyboardModifier.ControlModifier and not controller.interaction_policy.override():
        cursor = Qt.CursorShape.ArrowCursor
    elif uses_resize_handles(controller):
        if controller.edge_controller.relation_pending:
            cursor = Qt.CursorShape.CrossCursor
        elif effective_mode(controller) == InteractionMode.UNIVERSAL and (
            getattr(controller, "_universal_create_over", False)
            or getattr(controller, "_universal_creation_mode", None) is not None
        ):
            cursor = Qt.CursorShape.CrossCursor
        else:
            target = (
                controller._universal_resize_target
                or controller._universal_resize_hover
            )
            if target is not None:
                if isinstance(target.handle, tuple):
                    cursor = Qt.CursorShape.PointingHandCursor
                    owner = vertex_owner(controller, target.subject)
                    owner.active_vertex_index = target.handle[1]
                    item = controller.frame_document.item(target.subject)
                    geometry = frame_geometry(item)
                    points = geometry.points
                    index = target.handle[1]
                    controller.view.set_active_segment_line(
                        QPointF(*points[index]),
                        QPointF(*points[(index + 1) % len(points)]),
                    )
                else:
                    cursor = _cursor_for_handle(target.handle)
            else:
                controller.view.clear_active_segment_line()
                if effective_mode(controller) in {InteractionMode.UNIVERSAL, InteractionMode.SELECT}:
                    subject = choose_at_point(controller, mouse_pos, objects_only=True, cycle=True, remember=False)
                    cursor = (
                        Qt.CursorShape.OpenHandCursor
                        if subject is not None
                        else (Qt.CursorShape.CrossCursor if policy.allow_background_create else Qt.CursorShape.ArrowCursor)
                    )
                    if subject is not None and controller.frame_document.availability(
                        (subject,), geometry=False
                    ) is not None:
                        cursor = Qt.CursorShape.ArrowCursor
    elif effective_mode(controller) in ALL_CREATION_INTERACTION_MODES:
        cursor = Qt.CursorShape.CrossCursor
    elif effective_mode(controller) == InteractionMode.MOVE:
        if (
            choose_at_point(controller, mouse_pos, objects_only=True, remember=False)
            is not None
        ):
            cursor = Qt.CursorShape.OpenHandCursor
    elif effective_mode(controller) == InteractionMode.SELECT:
        if choose_at_point(controller, mouse_pos, objects_only=True, remember=False) is not None:
            cursor = Qt.CursorShape.OpenHandCursor
    controller.view.set_custom_cursor(cursor)


def _cursor_for_handle(handle_type: ResizeHandleType) -> Qt.CursorShape:
    if handle_type in [ResizeHandleType.TOP_LEFT, ResizeHandleType.BOTTOM_RIGHT]:
        return Qt.CursorShape.SizeFDiagCursor
    if handle_type in [ResizeHandleType.TOP_RIGHT, ResizeHandleType.BOTTOM_LEFT]:
        return Qt.CursorShape.SizeBDiagCursor
    if handle_type in [ResizeHandleType.TOP_MIDDLE, ResizeHandleType.BOTTOM_MIDDLE]:
        return Qt.CursorShape.SizeVerCursor
    if handle_type in [ResizeHandleType.MIDDLE_LEFT, ResizeHandleType.MIDDLE_RIGHT]:
        return Qt.CursorShape.SizeHorCursor
    return Qt.CursorShape.ArrowCursor
