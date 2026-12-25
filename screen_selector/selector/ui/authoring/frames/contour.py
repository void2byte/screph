"""Vertex editing for every Geometry V1 frame, through the shared transaction."""

from dataclasses import replace

from PySide6.QtCore import QCoreApplication, QPointF, Qt

from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_geometry,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
)
from screen_selector.selector.ui.authoring.frames.context import edit_reason, item_for
from screen_selector.selector.ui.authoring.frames.geometry import apply_plan


def contour_editing_active(controller):
    """Vertex keys are explicit, so Delete otherwise still deletes the object."""
    from screen_selector.shared.enums import InteractionMode
    subject = controller.selection_subject
    return bool(
        controller.mode == InteractionMode.RESIZE
        or (
            controller.mode == InteractionMode.UNIVERSAL
            and controller.frame_action_state.vertex_edit_subject == subject
            and (not controller.selection_set or tuple(controller.selection_set) == (subject,))
        )
    )


def edited_contour(controller, subjects):
    """The selected object whose vertices the keyboard edits now, or None."""
    subject = controller.selection_subject
    if subject not in subjects or not contour_editing_active(controller):
        return None
    geometry = frame_geometry(item_for(controller, subject))
    return subject if geometry is not None and geometry.points else None


def set_contour_editing(controller, subject, enabled):
    if not controller.can_switch_tool():
        return False
    geometry = frame_geometry(item_for(controller, subject))
    if enabled and (
        controller.selection_subject != subject
        or geometry is None or not geometry.points
        or edit_reason(controller, (subject,))
    ):
        return False
    controller.frame_action_state.vertex_edit_subject = subject if enabled else None
    controller.view.clear_active_segment_line()
    controller.update_view()
    return True


def vertex_owner(controller, subject):
    return (
        controller.element_controller
        if subject.kind.value == "element"
        else controller.feature_controller
    )


def vertex_position(
    controller, subject, point, modifiers=Qt.KeyboardModifier.NoModifier
):
    from screen_selector.selector.ui.canvas.interaction.frames.constraints import (
        snap_point,
    )

    state = controller.frame_action_state
    if state.snap_to_grid and not modifiers & Qt.KeyboardModifier.AltModifier:
        step = state.grid_size
        point = QPointF(round(point.x() / step) * step, round(point.y() / step) * step)
    return snap_point(
        controller,
        point,
        excluded=((subject.kind.value, subject.id),),
        modifiers=modifiers,
    )


def edit_vertex(controller, subject, operation, *, dx=0, dy=0, point=None):
    reason = edit_reason(controller, (subject,))
    if reason:
        report_block(controller, reason)
        return False
    geometry = frame_geometry(item_for(controller, subject))
    if geometry is None or not geometry.points:
        return False
    owner = vertex_owner(controller, subject)
    points = list(geometry.points)
    index = getattr(owner, "active_vertex_index", None)
    index = min(index if index is not None else 0, len(points) - 1)
    if operation in {"next", "previous"}:
        owner.active_vertex_index = (index + (1 if operation == "next" else -1)) % len(
            points
        )
        controller.update_view()
        return True
    if operation == "delete":
        if len(points) <= (3 if geometry.closed else 2):
            report_block(
                controller,
                QCoreApplication.translate(
                    "FrameActions", "Нельзя удалить последнюю необходимую вершину"
                ),
            )
            return True
        points.pop(index)
    elif operation == "move":
        x, y = points[index]
        point = vertex_position(controller, subject, QPointF(x + dx, y + dy))
        points[index] = (point.x(), point.y())
    elif operation == "insert":
        point = point or controller.current_mouse_pos
        x, y = point.x(), point.y()
        segments = len(points) if geometry.closed else len(points) - 1

        def projection(i):
            a, b = points[i], points[(i + 1) % len(points)]
            vx, vy = b[0] - a[0], b[1] - a[1]
            t = max(
                0,
                min(1, ((x - a[0]) * vx + (y - a[1]) * vy) / (vx * vx + vy * vy or 1)),
            )
            projected = (a[0] + t * vx, a[1] + t * vy)
            return ((projected[0] - x) ** 2 + (projected[1] - y) ** 2, i, projected)

        _distance, segment, projected = min(projection(i) for i in range(segments))
        if projected in points:
            return True
        index = segment + 1
        points.insert(index, projected)
    else:
        raise ValueError(operation)
    try:
        changed = replace(geometry, points=tuple(points))
        result = apply_plan(
            controller,
            (subject,),
            lambda _items: {(subject.kind.value, subject.id): changed},
            label=QCoreApplication.translate(
                "FrameActions", "Изменить вершины области"
            ),
        )
        if result:
            owner.active_vertex_index = min(index, len(points) - 1)
        return True
    except ValueError as error:
        report_block(controller, str(error))
        return True
