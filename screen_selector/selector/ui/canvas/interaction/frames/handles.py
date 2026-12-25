"""Zoom-aware resize handles shared by element, dataset and feature frames."""

from PySide6.QtCore import QRectF

from screen_selector.shared.enums import ResizeHandleType
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_geometry,
)


def handle_size(owner, *, hit=False):
    # The setting and minimum targets are in logical screen pixels, not image pixels.
    screen_size = max(float(owner._get_handle_size()), 18.0 if hit else 9.0)
    return screen_size / owner.view.scale_factor


def rect_handle_at_point(rect, point, *, hit_size):
    if rect.isNull() or hit_size <= 0:
        return None
    half = hit_size / 2.0
    x, y = point.x(), point.y()
    # Keep the middle half available for moving even at very small zoom levels.
    # The generous tolerance outside the frame remains available for resizing.
    inset_x = min(half, rect.width() / 4)
    inset_y = min(half, rect.height() / 4)
    near_left = rect.left() - half <= x <= rect.left() + inset_x
    near_right = rect.right() - inset_x <= x <= rect.right() + half
    near_top = rect.top() - half <= y <= rect.top() + inset_y
    near_bottom = rect.bottom() - inset_y <= y <= rect.bottom() + half
    if near_left and near_top:
        return ResizeHandleType.TOP_LEFT
    if near_right and near_top:
        return ResizeHandleType.TOP_RIGHT
    if near_left and near_bottom:
        return ResizeHandleType.BOTTOM_LEFT
    if near_right and near_bottom:
        return ResizeHandleType.BOTTOM_RIGHT
    if rect.left() - half <= x <= rect.right() + half:
        if near_top:
            return ResizeHandleType.TOP_MIDDLE
        if near_bottom:
            return ResizeHandleType.BOTTOM_MIDDLE
    if rect.top() - half <= y <= rect.bottom() + half:
        if near_left:
            return ResizeHandleType.MIDDLE_LEFT
        if near_right:
            return ResizeHandleType.MIDDLE_RIGHT
    return None


def _vertices(item):
    geometry = frame_geometry(item)
    if geometry is None or geometry.kind not in {"polygon", "polyline"}:
        return ()
    return geometry.points


def _bounds(item):
    bounds = frame_geometry(item).bounds
    return QRectF(bounds.left, bounds.top, bounds.width, bounds.height)


def vertex_index_at_point(owner, item, point):
    half = handle_size(owner, hit=True) / 2.0
    candidates = [
        ((x - point.x()) ** 2 + (y - point.y()) ** 2, index)
        for index, (x, y) in enumerate(_vertices(item))
        if abs(x - point.x()) <= half and abs(y - point.y()) <= half
    ]
    return min(candidates)[1] if candidates else None


def resize_handle_at_point(owner, item, point):
    if frame_geometry(item) is None:
        return None
    if _vertices(item):
        index = vertex_index_at_point(owner, item, point)
        return ("vertex", index) if index is not None else None
    return rect_handle_at_point(
        _bounds(item), point, hit_size=handle_size(owner, hit=True)
    )


def handle_distance(item, handle, point):
    """Image-pixel distance from the pointer to the border part a handle moves.

    Corners and vertices are points; side handles move the whole side, so the
    distance to that side's line is what tells neighbouring borders apart.
    """
    x, y = point.x(), point.y()
    if isinstance(handle, tuple):
        vx, vy = _vertices(item)[handle[1]]
        return ((vx - x) ** 2 + (vy - y) ** 2) ** 0.5
    rect = _bounds(item)
    corners = {
        ResizeHandleType.TOP_LEFT: (rect.left(), rect.top()),
        ResizeHandleType.TOP_RIGHT: (rect.right(), rect.top()),
        ResizeHandleType.BOTTOM_LEFT: (rect.left(), rect.bottom()),
        ResizeHandleType.BOTTOM_RIGHT: (rect.right(), rect.bottom()),
    }
    if handle in corners:
        cx, cy = corners[handle]
        return ((cx - x) ** 2 + (cy - y) ** 2) ** 0.5
    sides = {
        ResizeHandleType.TOP_MIDDLE: abs(y - rect.top()),
        ResizeHandleType.BOTTOM_MIDDLE: abs(y - rect.bottom()),
        ResizeHandleType.MIDDLE_LEFT: abs(x - rect.left()),
        ResizeHandleType.MIDDLE_RIGHT: abs(x - rect.right()),
    }
    return sides[handle]


def resize_handle_rects(owner, item):
    if item is None or frame_geometry(item) is None:
        return None
    size = handle_size(owner)
    points = _vertices(item)
    if points:
        handles = {}
        for index, (x, y) in enumerate(points):
            active = getattr(owner, "active_vertex_index", None) == index
            local_size = size * (1.5 if active else 1.0)
            key = ("vertex_active" if active else "vertex", index)
            handles[key] = QRectF(
                x - local_size / 2, y - local_size / 2, local_size, local_size
            )
        return handles
    rect = _bounds(item)
    anchors = {
        ResizeHandleType.TOP_LEFT: rect.topLeft(),
        ResizeHandleType.TOP_MIDDLE: (rect.topLeft() + rect.topRight()) / 2,
        ResizeHandleType.TOP_RIGHT: rect.topRight(),
        ResizeHandleType.MIDDLE_LEFT: (rect.topLeft() + rect.bottomLeft()) / 2,
        ResizeHandleType.MIDDLE_RIGHT: (rect.topRight() + rect.bottomRight()) / 2,
        ResizeHandleType.BOTTOM_LEFT: rect.bottomLeft(),
        ResizeHandleType.BOTTOM_MIDDLE: (rect.bottomLeft() + rect.bottomRight()) / 2,
        ResizeHandleType.BOTTOM_RIGHT: rect.bottomRight(),
    }
    return {
        key: QRectF(point.x() - size / 2, point.y() - size / 2, size, size)
        for key, point in anchors.items()
    }
