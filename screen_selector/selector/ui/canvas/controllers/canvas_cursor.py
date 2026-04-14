from __future__ import annotations

from PySide6.QtCore import QPointF, Qt

from screen_selector.shared.enums import InteractionMode, ResizeHandleType


def update_cursor_shape(controller, mouse_pos: QPointF) -> None:
    """Обновляет форму курсора в зависимости от режима и положения мыши."""
    if not controller.view:
        return

    new_cursor_shape = Qt.CursorShape.ArrowCursor

    if controller.mode == InteractionMode.RESIZE:
        selected_id = controller.graph_manager.selected_element_id
        if selected_id:
            selected_element = controller.elements_cache.get(selected_id)
            if selected_element and controller.element_controller:
                geometry_type = getattr(selected_element, "geometry_type", "rect")
                if geometry_type in ["polygon", "path"]:
                    vertex_index = (
                        controller.element_controller._get_polygon_vertex_index_at_point(
                            selected_element, mouse_pos
                        )
                    )
                    if vertex_index is not None:
                        new_cursor_shape = Qt.CursorShape.PointingHandCursor
                        previous_index = getattr(
                            controller.element_controller, "active_vertex_index", None
                        )
                        if previous_index != vertex_index:
                            controller.element_controller.active_vertex_index = vertex_index
                            controller.update_view()
                            try:
                                points = getattr(selected_element, "geometry_data", [])
                                if points and len(points) >= 2:
                                    p1 = QPointF(
                                        float(points[vertex_index][0]),
                                        float(points[vertex_index][1]),
                                    )
                                    p2 = QPointF(
                                        float(points[(vertex_index + 1) % len(points)][0]),
                                        float(points[(vertex_index + 1) % len(points)][1]),
                                    )
                                    controller.view.set_active_segment_line(p1, p2)
                                    if hasattr(
                                        controller.main_window_logic, "update_status_bar"
                                    ):
                                        grid_size = getattr(
                                            controller.element_controller, "grid_size", 5
                                        )
                                        controller.main_window_logic.update_status_bar(
                                            f"Вершина {vertex_index}: {int(p1.x())},{int(p1.y())}; Сетка {grid_size}"
                                        )
                            except Exception:
                                pass
                    else:
                        if (
                            getattr(controller.element_controller, "active_vertex_index", None)
                            is not None
                        ):
                            controller.element_controller.active_vertex_index = None
                            controller.update_view()
                            try:
                                controller.view.clear_active_segment_line()
                            except Exception:
                                pass

                        handle_type = controller.element_controller._get_resize_handle_at_point(
                            selected_element, mouse_pos
                        )
                        if handle_type:
                            new_cursor_shape = _cursor_for_handle(handle_type)
                else:
                    handle_type = controller.element_controller._get_resize_handle_at_point(
                        selected_element, mouse_pos
                    )
                    if handle_type:
                        new_cursor_shape = _cursor_for_handle(handle_type)
    elif controller.mode in [
        InteractionMode.CREATE,
        InteractionMode.CREATE_ELLIPSE,
        InteractionMode.CREATE_POLYGON,
        InteractionMode.CREATE_LASSO,
    ]:
        new_cursor_shape = Qt.CursorShape.CrossCursor
    elif controller.mode == InteractionMode.MOVE:
        element_under_cursor = (
            controller.element_controller._find_element_at_point(mouse_pos)
            if controller.element_controller
            else None
        )
        if element_under_cursor:
            new_cursor_shape = Qt.CursorShape.OpenHandCursor

    controller.view.set_custom_cursor(new_cursor_shape)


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
