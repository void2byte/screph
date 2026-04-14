from __future__ import annotations

import logging

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QCursor

from screen_selector.shared.enums import InteractionMode, ResizeHandleType

from .context_menu_builder import build_vertex_context_menu
from .creation_controller import finalize_lasso
from .geometry_utils import compute_bbox
from .hit_test_service import vertex_index_at_point
from .lifecycle_helpers import register_created_element
from .move_resize_controller import move_element

logger = logging.getLogger(__name__)


def handle_mouse_press(controller, event, mode) -> None:
    logger.debug("ElementController: Mouse Press, Mode: %s", mode)
    pos = controller.view.map_widget_to_canvas(event.position())

    if mode in [InteractionMode.CREATE, InteractionMode.CREATE_ELLIPSE]:
        controller.start_point = pos
        controller.current_point = controller.start_point
        controller.is_creating_element = True
        return

    if mode == InteractionMode.CREATE_POLYGON:
        if not controller.is_creating_polygon:
            controller.is_creating_polygon = True
            controller.polygon_points = []
            controller.polygon_snap_to_start = False
        if controller.polygon_snap_to_start and len(controller.polygon_points) >= 2:
            controller.finish_polygon_creation(force_close=True)
            return
        controller.polygon_points.append(pos)
        controller.polygon_preview_point = None
        controller.canvas_controller.update_view()
        return

    if mode == InteractionMode.CREATE_LASSO:
        controller.is_creating_lasso = True
        controller.lasso_points = [pos]
        controller.lasso_snap_to_start = False
        controller.canvas_controller.update_view()
        return

    if mode == InteractionMode.SELECT:
        _handle_select_press(controller, pos)
        return

    if mode == InteractionMode.MOVE:
        _handle_move_press(controller, pos)
        return

    if mode == InteractionMode.RESIZE:
        _handle_resize_press(controller, event, pos)


def handle_mouse_move(controller, event, mode) -> None:
    pos = controller.view.map_widget_to_canvas(event.position())

    if (
        mode in [InteractionMode.CREATE, InteractionMode.CREATE_ELLIPSE]
        and controller.is_creating_element
        and event.buttons() & Qt.MouseButton.LeftButton
    ):
        controller.current_point = pos
        controller.canvas_controller.update_view()
        return

    if mode == InteractionMode.CREATE_POLYGON and controller.is_creating_polygon:
        _update_polygon_preview(controller, pos)
        controller.canvas_controller.update_view()
        return

    if (
        mode == InteractionMode.CREATE_LASSO
        and controller.is_creating_lasso
        and (event.buttons() & Qt.MouseButton.LeftButton)
    ):
        _update_lasso_preview(controller, pos)
        controller.canvas_controller.update_view()
        return

    if (
        mode == InteractionMode.MOVE
        and controller.is_moving_element
        and controller.element_being_moved_id
        and (event.buttons() & Qt.MouseButton.LeftButton)
    ):
        _handle_move_drag(controller, pos)
        controller.canvas_controller.update_view()
        return

    if (
        mode == InteractionMode.RESIZE
        and controller.is_resizing_element
        and controller.element_being_resized_id
        and (event.buttons() & Qt.MouseButton.LeftButton)
    ):
        if _handle_polygon_vertex_drag(controller, pos):
            controller.canvas_controller.update_view()
            return
        _handle_rect_resize_drag(controller, pos)
        controller.canvas_controller.update_view()


def handle_mouse_release(controller, event, mode) -> None:
    logger.debug("ElementController: Mouse Release, Mode: %s", mode)

    if mode in [InteractionMode.CREATE, InteractionMode.CREATE_ELLIPSE] and controller.is_creating_element:
        _finalize_rect_or_ellipse_creation(controller, mode)
    elif mode == InteractionMode.CREATE_LASSO and controller.is_creating_lasso:
        _finalize_lasso_creation(controller)
    elif mode == InteractionMode.MOVE and controller.is_moving_element:
        _finish_move(controller)
    elif mode == InteractionMode.RESIZE and controller.is_resizing_element:
        _finish_resize(controller)

    controller.reset_state()
    controller.canvas_controller.update_view()


def _handle_select_press(controller, pos: QPointF) -> None:
    element_under_cursor = controller._find_element_at_point(pos)
    if element_under_cursor:
        if controller.selection_manager.selected_element_id != element_under_cursor.id:
            controller.selection_manager.select_element(element_under_cursor.id)
            logger.debug(
                "ElementController: Выбран элемент %s в режиме SELECT.",
                element_under_cursor.id,
            )
            controller.element_selected.emit(element_under_cursor.id)
        return

    if controller.selection_manager.selected_element_id is not None:
        controller.selection_manager.select_element(None)
        logger.debug("ElementController: Выделение снято (клик по пустому месту).")
        controller.element_selected.emit(None)


def _handle_move_press(controller, pos: QPointF) -> None:
    element_to_move = controller._find_element_at_point(pos)
    if not element_to_move:
        return

    if controller.selection_manager.selected_element_id != element_to_move.id:
        controller.selection_manager.select_element(element_to_move.id)
        logger.debug(
            "ElementController: Элемент %s выбран для перемещения.",
            element_to_move.id,
        )
        controller.element_selected.emit(element_to_move.id)

    controller.is_moving_element = True
    controller.element_being_moved_id = element_to_move.id
    controller.drag_start_mouse_pos = pos
    controller.drag_start_element_pos = QPointF(element_to_move.x1, element_to_move.y1)
    gtype = getattr(element_to_move, "geometry_type", "rect")
    if (
        gtype in ["polygon", "path"]
        and hasattr(element_to_move, "geometry_data")
        and element_to_move.geometry_data
    ):
        controller.drag_start_geometry_points = list(element_to_move.geometry_data)
    else:
        controller.drag_start_geometry_points = None
    logger.debug(
        "ElementController: Начато перемещение элемента %s",
        element_to_move.id,
    )


def _handle_resize_press(controller, event, pos: QPointF) -> None:
    element_at_click = controller._find_element_at_point(pos)
    try:
        if event.button() == Qt.MouseButton.RightButton:
            target = element_at_click
            if not target:
                sel_id = controller.selection_manager.selected_element_id
                target = controller.elements_cache.get(sel_id) if sel_id else None
            if target and getattr(target, "geometry_type", "rect") in ["polygon", "path"]:
                menu = build_vertex_context_menu(
                    controller.view,
                    target,
                    pos,
                    controller.settings_accessor,
                    on_delete_vertex=lambda vidx: (
                        setattr(controller, "active_vertex_index", vidx),
                        controller.delete_active_vertex(),
                    ),
                    on_insert_vertex=lambda point: controller._insert_vertex_on_nearest_edge(
                        target, point
                    ),
                )
                global_pos = (
                    controller.view.mapToGlobal(controller.view.mapFromCanvas(pos))
                    if hasattr(controller.view, "mapFromCanvas")
                    else QCursor.pos()
                )
                menu.exec(global_pos)
                return
    except Exception:
        pass

    if element_at_click:
        if controller.selection_manager.selected_element_id != element_at_click.id:
            controller.selection_manager.select_element(element_at_click.id)
            logger.debug(
                "ElementController: Элемент %s выбран по клику в режиме RESIZE.",
                element_at_click.id,
            )
            controller.element_selected.emit(element_at_click.id)
        _start_resize_for_element(controller, element_at_click, pos)
        return

    if controller.selection_manager.selected_element_id is not None:
        controller.selection_manager.select_element(None)
        logger.debug(
            "ElementController: Выделение снято (клик по пустому месту в режиме RESIZE)."
        )
        controller.element_selected.emit(None)


def _start_resize_for_element(controller, element, pos: QPointF) -> None:
    if getattr(element, "geometry_type", "rect") in ["polygon", "path"]:
        vidx = vertex_index_at_point(
            element,
            pos,
            controller.settings_accessor.get_handle_size(),
        )
        if vidx is not None:
            controller.is_resizing_element = True
            controller.element_being_resized_id = element.id
            controller.resize_handle_type = None
            controller.active_vertex_index = vidx
            controller.drag_start_mouse_pos_resize = pos
            logger.debug(
                "ElementController: Начато перемещение вершины %s элемента %s",
                vidx,
                element.id,
            )
            return

    handle = controller._get_resize_handle_at_point(element, pos)
    if not handle:
        return
    controller.is_resizing_element = True
    controller.element_being_resized_id = element.id
    controller.resize_handle_type = handle
    controller.drag_start_mouse_pos_resize = pos
    controller.drag_start_element_rect_resize = element.rect_qrectf
    logger.debug(
        "ElementController: Начато изменение размера элемента %s с маркера %s",
        element.id,
        handle.value,
    )


def _update_polygon_preview(controller, pos: QPointF) -> None:
    if controller.polygon_points:
        start = controller.polygon_points[0]
        dx = pos.x() - start.x()
        dy = pos.y() - start.y()
        controller.polygon_snap_to_start = (
            dx * dx + dy * dy
        ) ** 0.5 <= controller._get_close_snap_radius()
        controller.polygon_preview_point = start if controller.polygon_snap_to_start else pos
    else:
        controller.polygon_preview_point = pos
        controller.polygon_snap_to_start = False


def _update_lasso_preview(controller, pos: QPointF) -> None:
    controller.lasso_points.append(pos)
    if controller.lasso_points:
        start = controller.lasso_points[0]
        dx = pos.x() - start.x()
        dy = pos.y() - start.y()
        controller.lasso_snap_to_start = (
            dx * dx + dy * dy
        ) ** 0.5 <= controller._get_close_snap_radius()


def _handle_move_drag(controller, pos: QPointF) -> None:
    moved_element = controller.elements_cache.get(controller.element_being_moved_id)
    if not (moved_element and controller.drag_start_mouse_pos and controller.drag_start_element_pos):
        return

    delta_x = pos.x() - controller.drag_start_mouse_pos.x()
    delta_y = pos.y() - controller.drag_start_mouse_pos.y()
    gtype = getattr(moved_element, "geometry_type", "rect")
    if (
        gtype in ["polygon", "path"]
        and hasattr(controller, "drag_start_geometry_points")
        and controller.drag_start_geometry_points
    ):
        new_points, bbox = move_element(
            controller.drag_start_geometry_points,
            delta_x,
            delta_y,
            base_points=controller.drag_start_geometry_points,
        )
        setattr(moved_element, "geometry_data", new_points)
        moved_element.x1, moved_element.y1, moved_element.x2, moved_element.y2 = bbox
        return

    new_x1 = controller.drag_start_element_pos.x() + delta_x
    new_y1 = controller.drag_start_element_pos.y() + delta_y
    width = moved_element.x2 - moved_element.x1
    height = moved_element.y2 - moved_element.y1
    moved_element.x1 = int(new_x1)
    moved_element.y1 = int(new_y1)
    moved_element.x2 = int(new_x1 + width)
    moved_element.y2 = int(new_y1 + height)


def _handle_polygon_vertex_drag(controller, pos: QPointF) -> bool:
    resized_element = controller.elements_cache.get(controller.element_being_resized_id)
    if not (
        resized_element
        and getattr(resized_element, "geometry_type", "rect") in ["polygon", "path"]
        and hasattr(controller, "active_vertex_index")
        and controller.active_vertex_index is not None
    ):
        return False

    points = list(getattr(resized_element, "geometry_data", []))
    nx = float(pos.x())
    ny = float(pos.y())
    if controller.snap_to_grid and controller.grid_size > 0:
        gs = float(controller.grid_size)
        nx = round(nx / gs) * gs
        ny = round(ny / gs) * gs
    points[controller.active_vertex_index] = (nx, ny)
    setattr(resized_element, "geometry_data", points)
    (
        resized_element.x1,
        resized_element.y1,
        resized_element.x2,
        resized_element.y2,
    ) = compute_bbox(points)
    return True


def _handle_rect_resize_drag(controller, pos: QPointF) -> None:
    resized_element = controller.elements_cache.get(controller.element_being_resized_id)
    if not (
        resized_element
        and controller.drag_start_mouse_pos_resize
        and controller.drag_start_element_rect_resize
        and controller.resize_handle_type
    ):
        return

    start_rect = controller.drag_start_element_rect_resize
    new_x1, new_y1, new_x2, new_y2 = (
        start_rect.left(),
        start_rect.top(),
        start_rect.right(),
        start_rect.bottom(),
    )

    current_mouse_x = pos.x()
    current_mouse_y = pos.y()

    if controller.resize_handle_type == ResizeHandleType.TOP_LEFT:
        new_x1 = current_mouse_x
        new_y1 = current_mouse_y
    elif controller.resize_handle_type == ResizeHandleType.TOP_MIDDLE:
        new_y1 = current_mouse_y
    elif controller.resize_handle_type == ResizeHandleType.TOP_RIGHT:
        new_x2 = current_mouse_x
        new_y1 = current_mouse_y
    elif controller.resize_handle_type == ResizeHandleType.MIDDLE_LEFT:
        new_x1 = current_mouse_x
    elif controller.resize_handle_type == ResizeHandleType.MIDDLE_RIGHT:
        new_x2 = current_mouse_x
    elif controller.resize_handle_type == ResizeHandleType.BOTTOM_LEFT:
        new_x1 = current_mouse_x
        new_y2 = current_mouse_y
    elif controller.resize_handle_type == ResizeHandleType.BOTTOM_MIDDLE:
        new_y2 = current_mouse_y
    elif controller.resize_handle_type == ResizeHandleType.BOTTOM_RIGHT:
        new_x2 = current_mouse_x
        new_y2 = current_mouse_y

    if new_x1 > new_x2:
        new_x1, new_x2 = new_x2, new_x1
    if new_y1 > new_y2:
        new_y1, new_y2 = new_y2, new_y1

    current_width = new_x2 - new_x1
    current_height = new_y2 - new_y1
    min_w, min_h = _get_min_size(controller)

    if current_width < min_w:
        if controller.resize_handle_type in [
            ResizeHandleType.TOP_LEFT,
            ResizeHandleType.MIDDLE_LEFT,
            ResizeHandleType.BOTTOM_LEFT,
        ]:
            new_x1 = new_x2 - min_w
        else:
            new_x2 = new_x1 + min_w

    if current_height < min_h:
        if controller.resize_handle_type in [
            ResizeHandleType.TOP_LEFT,
            ResizeHandleType.TOP_MIDDLE,
            ResizeHandleType.TOP_RIGHT,
        ]:
            new_y1 = new_y2 - min_h
        else:
            new_y2 = new_y1 + min_h

    resized_element.x1 = int(new_x1)
    resized_element.y1 = int(new_y1)
    resized_element.x2 = int(new_x2)
    resized_element.y2 = int(new_y2)


def _finalize_rect_or_ellipse_creation(controller, mode) -> None:
    if controller.start_point and controller.current_point:
        rect = QRectF(controller.start_point, controller.current_point).normalized()
        min_w, min_h = _get_min_size(controller)
        if rect.width() >= min_w and rect.height() >= min_h:
            new_element = controller._finish_creating_element(rect)
            register_created_element(
                controller,
                new_element,
                "ellipse" if mode == InteractionMode.CREATE_ELLIPSE else "rect",
                None,
            )
    controller.is_creating_element = False
    controller.start_point = None
    controller.current_point = None


def _finalize_lasso_creation(controller) -> None:
    if not controller.lasso_points or len(controller.lasso_points) < 3:
        logger.debug(
            "ElementController: Недостаточно точек для лассo (минимум 3). Отмена создания."
        )
        controller.is_creating_lasso = False
        controller.lasso_points = []
        return

    always_close = controller.settings_accessor.get_always_close_lasso()
    pts, bbox = finalize_lasso(
        controller.lasso_points,
        always_close=always_close,
        snap_to_start=controller.lasso_snap_to_start,
        simplify_tol=controller.settings_accessor.get_simplify_tolerance(),
    )
    rect = QRectF(bbox[0], bbox[1], bbox[2] - bbox[0], bbox[3] - bbox[1])
    new_element = controller._finish_creating_element(rect)
    register_created_element(controller, new_element, "path", pts)
    controller.is_creating_lasso = False
    controller.lasso_points = []


def _finish_move(controller) -> None:
    if controller.element_being_moved_id:
        logger.debug(
            "ElementController: Завершено перемещение элемента %s",
            controller.element_being_moved_id,
        )
    controller.is_moving_element = False
    controller.element_being_moved_id = None
    controller.drag_start_mouse_pos = None
    controller.drag_start_element_pos = None
    if hasattr(controller, "drag_start_geometry_points"):
        controller.drag_start_geometry_points = None
    controller.canvas_controller.data_manager.trigger_auto_save()


def _finish_resize(controller) -> None:
    if controller.element_being_resized_id:
        logger.debug(
            "ElementController: Завершено изменение размера элемента %s",
            controller.element_being_resized_id,
        )
    controller.is_resizing_element = False
    controller.element_being_resized_id = None
    controller.resize_handle_type = None
    controller.drag_start_mouse_pos_resize = None
    controller.drag_start_element_rect_resize = None
    controller.canvas_controller.data_manager.trigger_auto_save()


def _get_min_size(controller) -> tuple[int, int]:
    try:
        settings_manager = controller.canvas_controller.main_window_logic.settings_manager
        min_w = int(settings_manager.get_setting("selection.min_width", 1, expected_type=int))
        min_h = int(settings_manager.get_setting("selection.min_height", 1, expected_type=int))
        return min_w, min_h
    except Exception:
        return 1, 1
