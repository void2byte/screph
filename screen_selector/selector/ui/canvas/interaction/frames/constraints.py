"""Shared pointer constraints for ordinary, dataset and feature geometry."""

from PySide6.QtCore import QPointF, QRectF, Qt

from screen_selector.shared.enums import ResizeHandleType as Handle
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_geometry,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    source_affinity,
)


def snap_axes(controller, excluded=()):
    xs, ys = [], []
    source = controller.image_source
    if source is not None:
        xs.extend((0, source.image.width()))
        ys.extend((0, source.image.height()))
    excluded = set(excluded)
    for kind, items in (
        ("element", controller.visible_elements_map()),
        ("feature", controller.visible_features_map()),
    ):
        for key, item in items.items():
            geometry = frame_geometry(item)
            if (kind, key) in excluded or geometry is None:
                continue
            if source is not None and source_affinity(controller, item) != "current":
                continue
            b = geometry.bounds
            xs.extend((b.left, b.right, b.center[0]))
            ys.extend((b.top, b.bottom, b.center[1]))
    return xs, ys


def _offset(values, targets, tolerance):
    best = None
    for target in targets:
        for value in values:
            delta = target - value
            if abs(delta) <= tolerance and (best is None or abs(delta) < abs(best)):
                best = delta
    return best or 0


def snap_point(
    controller, point, *, excluded=(), modifiers=Qt.KeyboardModifier.NoModifier
):
    if (
        not controller.frame_action_state.snap
        or modifiers & Qt.KeyboardModifier.AltModifier
    ):
        return point
    xs, ys = snap_axes(controller, excluded)
    tolerance = 6 / controller.view.scale_factor
    return QPointF(
        point.x() + _offset((point.x(),), xs, tolerance),
        point.y() + _offset((point.y(),), ys, tolerance),
    )


def translation_delta(controller, session, point, modifiers):
    dx, dy = point.x() - session.origin[0], point.y() - session.origin[1]
    horizontal = abs(dx) >= abs(dy)
    axis = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    if axis:
        if horizontal:
            dy = 0
        else:
            dx = 0
    if (
        controller.frame_action_state.snap
        and not modifiers & Qt.KeyboardModifier.AltModifier
    ):
        excluded = [("element", key) for key in session.elements] + [
            ("feature", key) for key in session.features
        ]
        xs, ys = snap_axes(controller, excluded)
        bounds = [(s.x1, s.y1, s.x2, s.y2) for s in session.element_snapshots.values()]
        bounds.extend(
            (
                s.geometry.x,
                s.geometry.y,
                s.geometry.x + s.geometry.w,
                s.geometry.y + s.geometry.h,
            )
            for s in session.feature_snapshots.values()
            if s.geometry is not None
        )
        tolerance = 6 / controller.view.scale_factor
        if bounds:
            left, top = min(b[0] for b in bounds), min(b[1] for b in bounds)
            right, bottom = max(b[2] for b in bounds), max(b[3] for b in bounds)
            if not axis or horizontal:
                dx += _offset(
                    (left + dx, right + dx, (left + right) / 2 + dx), xs, tolerance
                )
            if not axis or not horizontal:
                dy += _offset(
                    (top + dy, bottom + dy, (top + bottom) / 2 + dy), ys, tolerance
                )
    return round(dx), round(dy)


def resized_rect(start, handle, point, *, minimum=(1, 1), proportions=False):
    left, top, right, bottom = start.left(), start.top(), start.right(), start.bottom()
    change_left = handle in {Handle.TOP_LEFT, Handle.MIDDLE_LEFT, Handle.BOTTOM_LEFT}
    change_right = handle in {
        Handle.TOP_RIGHT,
        Handle.MIDDLE_RIGHT,
        Handle.BOTTOM_RIGHT,
    }
    change_top = handle in {Handle.TOP_LEFT, Handle.TOP_MIDDLE, Handle.TOP_RIGHT}
    change_bottom = handle in {
        Handle.BOTTOM_LEFT,
        Handle.BOTTOM_MIDDLE,
        Handle.BOTTOM_RIGHT,
    }
    if change_left:
        left = point.x()
    if change_right:
        right = point.x()
    if change_top:
        top = point.y()
    if change_bottom:
        bottom = point.y()
    width, height = max(minimum[0], abs(right - left)), max(
        minimum[1], abs(bottom - top)
    )
    if proportions and start.width() > 0 and start.height() > 0:
        ratio = start.width() / start.height()
        if not (change_left or change_right):
            width = height * ratio
        elif not (change_top or change_bottom):
            height = width / ratio
        elif abs(width / start.width() - 1) >= abs(height / start.height() - 1):
            height = width / ratio
        else:
            width = height * ratio
        scale = max(1, minimum[0] / width, minimum[1] / height)
        width, height = width * scale, height * scale
    x = right - width if change_left and left <= right else min(left, right)
    y = bottom - height if change_top and top <= bottom else min(top, bottom)
    if proportions:
        if not (change_left or change_right):
            x = start.center().x() - width / 2
        if not (change_top or change_bottom):
            y = start.center().y() - height / 2
    return QRectF(x, y, width, height)
