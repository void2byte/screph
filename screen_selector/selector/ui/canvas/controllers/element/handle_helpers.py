from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.shared.enums import ResizeHandleType

from .hit_test_service import vertex_index_at_point


def get_resize_handle_at_point(
    controller, element: ScreenElement, point: QPointF
) -> ResizeHandleType | None:
    if not element:
        return None

    rect = element.rect_qrectf
    handle_size = controller._get_handle_size()
    half_handle = handle_size / 2.0

    handles = {
        ResizeHandleType.TOP_LEFT: QRectF(
            rect.left() - half_handle,
            rect.top() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.TOP_MIDDLE: QRectF(
            rect.center().x() - half_handle,
            rect.top() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.TOP_RIGHT: QRectF(
            rect.right() - half_handle,
            rect.top() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.MIDDLE_LEFT: QRectF(
            rect.left() - half_handle,
            rect.center().y() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.MIDDLE_RIGHT: QRectF(
            rect.right() - half_handle,
            rect.center().y() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.BOTTOM_LEFT: QRectF(
            rect.left() - half_handle,
            rect.bottom() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.BOTTOM_MIDDLE: QRectF(
            rect.center().x() - half_handle,
            rect.bottom() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.BOTTOM_RIGHT: QRectF(
            rect.right() - half_handle,
            rect.bottom() - half_handle,
            handle_size,
            handle_size,
        ),
    }

    for handle_type, handle_rect in handles.items():
        if handle_rect.contains(point):
            return handle_type
    return None


def get_polygon_vertex_index_at_point(
    controller, element: ScreenElement, point: QPointF
) -> Optional[int]:
    geometry_type = getattr(element, "geometry_type", "rect")
    if geometry_type not in ["polygon", "path"]:
        return None
    return vertex_index_at_point(element, point, controller._get_handle_size())


def get_resize_handles_rects(controller, element_id: str) -> dict | None:
    element = controller.elements_cache.get(element_id)
    if not element:
        return None

    geometry_type = getattr(element, "geometry_type", "rect")
    handle_size = controller._get_handle_size()
    if geometry_type in ["polygon", "path"]:
        points = getattr(element, "geometry_data", [])
        handles = {}
        for index, (x, y) in enumerate(points):
            size = handle_size * (
                1.5
                if hasattr(controller, "active_vertex_index")
                and controller.active_vertex_index == index
                else 1.0
            )
            half_local = size / 2.0
            key = (
                ("vertex_active", index)
                if hasattr(controller, "active_vertex_index")
                and controller.active_vertex_index == index
                else ("vertex", index)
            )
            handles[key] = QRectF(float(x) - half_local, float(y) - half_local, size, size)
        return handles

    rect = element.rect_qrectf
    half_handle = handle_size / 2.0
    return {
        ResizeHandleType.TOP_LEFT: QRectF(
            rect.left() - half_handle,
            rect.top() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.TOP_MIDDLE: QRectF(
            rect.center().x() - half_handle,
            rect.top() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.TOP_RIGHT: QRectF(
            rect.right() - half_handle,
            rect.top() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.MIDDLE_LEFT: QRectF(
            rect.left() - half_handle,
            rect.center().y() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.MIDDLE_RIGHT: QRectF(
            rect.right() - half_handle,
            rect.center().y() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.BOTTOM_LEFT: QRectF(
            rect.left() - half_handle,
            rect.bottom() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.BOTTOM_MIDDLE: QRectF(
            rect.center().x() - half_handle,
            rect.bottom() - half_handle,
            handle_size,
            handle_size,
        ),
        ResizeHandleType.BOTTOM_RIGHT: QRectF(
            rect.right() - half_handle,
            rect.bottom() - half_handle,
            handle_size,
            handle_size,
        ),
    }
