from __future__ import annotations

import logging

from PySide6.QtCore import QPoint, QPointF, Qt

from screen_selector.shared.enums import InteractionMode

logger = logging.getLogger(__name__)


def handle_mouse_press(controller, event) -> None:
    controller.current_mouse_pos = controller.view.map_widget_to_canvas(event.position())

    try:
        if event.button() == Qt.MouseButton.RightButton:
            pos_canvas = controller.view.map_widget_to_canvas(event.position())
            marker = None
            if hasattr(controller.view, "edge_renderer"):
                marker = controller.view.edge_renderer.get_marker_at_pos(pos_canvas)
            if (
                marker
                and marker.get("type") == "mid"
                and hasattr(controller.edge_controller, "show_edge_context_menu")
            ):
                global_pos = (
                    event.globalPosition() if hasattr(event, "globalPosition") else None
                )
                controller.edge_controller.show_edge_context_menu(
                    marker.get("edge_id"),
                    global_pos,
                )
                return
            if hasattr(controller.view, "edge_renderer") and hasattr(
                controller.edge_controller, "show_edge_context_menu"
            ):
                hit_width = controller._get_edge_hit_width_canvas()
                edge_info = controller.view.edge_renderer.get_edge_at_pos(
                    pos_canvas,
                    hit_width,
                )
                if edge_info:
                    global_pos = (
                        event.globalPosition()
                        if hasattr(event, "globalPosition")
                        else None
                    )
                    controller.edge_controller.show_edge_context_menu(
                        edge_info.get("edge_id"),
                        global_pos,
                    )
                    return
    except Exception:
        pass

    if event.button() == Qt.MouseButton.LeftButton:
        try:
            cv_panel = getattr(controller.main_window_logic, "cv_panel", None)
            if cv_panel is None:
                cv_panel = getattr(controller.main_window_logic, "cv_panel_widget", None)
            if cv_panel and hasattr(cv_panel, "handle_canvas_click"):
                pos_canvas = controller.view.map_widget_to_canvas(event.position())
                ctrl_pressed = bool(
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier
                )
                if cv_panel.handle_canvas_click(
                    int(pos_canvas.x()),
                    int(pos_canvas.y()),
                    ctrl_pressed=ctrl_pressed,
                ):
                    logger.debug(
                        "CanvasController: Клик по canvas обработан CVPanel (pos=%s,%s, ctrl=%s)",
                        int(pos_canvas.x()),
                        int(pos_canvas.y()),
                        ctrl_pressed,
                    )
                    controller.update_view()
                    return
        except Exception as e:
            logger.debug("CanvasController: Ошибка клика для CVPanel: %s", e)

    if (
        controller.mode == InteractionMode.HIERARCHY
        and controller.edge_controller.handle_mouse_press(event, controller.mode)
    ):
        controller.main_window_logic.ui_manager.auto_finalize_if_pending()
        controller.update_view()
        return

    editable_modes = [
        InteractionMode.CREATE,
        InteractionMode.CREATE_ELLIPSE,
        InteractionMode.CREATE_POLYGON,
        InteractionMode.CREATE_LASSO,
        InteractionMode.SELECT,
        InteractionMode.MOVE,
        InteractionMode.RESIZE,
    ]
    if controller.mode in editable_modes and controller.element_controller:
        if controller.mode in [
            InteractionMode.CREATE,
            InteractionMode.CREATE_ELLIPSE,
            InteractionMode.CREATE_POLYGON,
            InteractionMode.CREATE_LASSO,
        ]:
            controller.main_window_logic.ui_manager.auto_finalize_if_pending()
        controller.element_controller.handle_mouse_press(event, controller.mode)
    elif controller.mode != InteractionMode.HIERARCHY:
        logger.warning(
            "CanvasController: Mouse Press в режиме %s не обработан ElementController.",
            controller.mode.name,
        )

    controller.update_view()


def handle_mouse_move(controller, event) -> None:
    controller.current_mouse_pos = controller.view.map_widget_to_canvas(event.position())

    if controller.main_window_logic and hasattr(controller.main_window_logic, "ui_manager"):
        canvas_pos = event.position()
        view_global_pos = controller.view.mapToGlobal(
            QPoint(int(canvas_pos.x()), int(canvas_pos.y()))
        )
        controller.main_window_logic.ui_manager.update_magnifier_position(
            QPointF(view_global_pos)
        )

    try:
        cv_panel = getattr(controller.main_window_logic, "cv_panel", None)
        if cv_panel is None:
            cv_panel = getattr(controller.main_window_logic, "cv_panel_widget", None)
        if cv_panel and hasattr(cv_panel, "handle_canvas_hover"):
            pos_canvas = controller.view.map_widget_to_canvas(event.position())
            if cv_panel.handle_canvas_hover(int(pos_canvas.x()), int(pos_canvas.y())):
                logger.debug(
                    "CanvasController: Наведение по canvas обработано CVPanel (pos=%s,%s)",
                    int(pos_canvas.x()),
                    int(pos_canvas.y()),
                )
                controller.update_view()
    except Exception as e:
        logger.debug("CanvasController: Ошибка обработки наведения для CVPanel: %s", e)

    if (
        controller.edge_controller.is_dragging_edge
        or controller.edge_controller.temp_connection_possible
    ):
        controller.edge_controller.handle_mouse_move(event, controller.mode)
        controller.update_view()
        return

    if controller.mode in [
        InteractionMode.CREATE,
        InteractionMode.CREATE_ELLIPSE,
        InteractionMode.CREATE_POLYGON,
        InteractionMode.CREATE_LASSO,
        InteractionMode.MOVE,
        InteractionMode.RESIZE,
    ] and controller.element_controller:
        controller.element_controller.handle_mouse_move(event, controller.mode)
        controller.update_view()
        return

    _update_edge_hover(controller, event)
    _update_element_hover(controller, event)
    controller.update_view()


def handle_mouse_release(controller, event) -> None:
    controller.current_mouse_pos = controller.view.map_widget_to_canvas(event.position())

    if controller.edge_controller.is_dragging_edge:
        controller.edge_controller.handle_mouse_release(event, controller.mode)
        controller.update_view()
        return

    if controller.mode in [
        InteractionMode.CREATE,
        InteractionMode.CREATE_ELLIPSE,
        InteractionMode.CREATE_POLYGON,
        InteractionMode.CREATE_LASSO,
        InteractionMode.MOVE,
        InteractionMode.RESIZE,
    ] and controller.element_controller:
        controller.element_controller.handle_mouse_release(event, controller.mode)
    elif controller.mode == InteractionMode.SELECT and controller.element_controller:
        controller.element_controller.handle_mouse_release(event, controller.mode)

    controller._update_cursor_shape(
        controller.view.map_widget_to_canvas(event.position())
    )
    controller.update_view()


def handle_mouse_double_click(controller, event) -> None:
    pos = controller.view.map_widget_to_canvas(event.position())
    if controller.mode == InteractionMode.CREATE_POLYGON and controller.element_controller:
        controller.element_controller.finish_polygon_creation()
        controller.update_view()
        return

    if controller.mode == InteractionMode.RESIZE and controller.element_controller:
        selected_id = controller.graph_manager.selected_element_id
        elem = controller.elements_cache.get(selected_id) if selected_id else None
        if elem and getattr(elem, "geometry_type", "rect") in ["polygon", "path"]:
            vidx = controller.element_controller._get_polygon_vertex_index_at_point(
                elem,
                pos,
            )
            if vidx is not None:
                controller.element_controller.active_vertex_index = vidx
                controller.element_controller.delete_active_vertex()
                controller.update_view()
                return
            controller.element_controller._insert_vertex_on_nearest_edge(elem, pos)
            controller.update_view()


def handle_mouse_wheel(controller, event) -> None:
    delta_y = 0
    try:
        delta_y = event.angleDelta().y()
    except Exception:
        delta_y = 0
    if not controller.main_window_logic:
        return

    anchor_pos = None
    try:
        anchor_pos = event.position()
    except Exception:
        anchor_pos = None

    if delta_y > 0:
        if anchor_pos is not None and hasattr(controller.main_window_logic, "zoom_in_at"):
            controller.main_window_logic.zoom_in_at(anchor_pos)
        elif hasattr(controller.main_window_logic, "zoom_in"):
            controller.main_window_logic.zoom_in()
    elif delta_y < 0:
        if anchor_pos is not None and hasattr(
            controller.main_window_logic, "zoom_out_at"
        ):
            controller.main_window_logic.zoom_out_at(anchor_pos)
        elif hasattr(controller.main_window_logic, "zoom_out"):
            controller.main_window_logic.zoom_out()


def _update_edge_hover(controller, event) -> None:
    try:
        pos_canvas = controller.view.map_widget_to_canvas(event.position())
        hovered_marker = None
        if hasattr(controller.view, "edge_renderer"):
            hovered_marker = controller.view.edge_renderer.get_marker_at_pos(pos_canvas)
        if hovered_marker and hovered_marker.get("type") == "mid":
            controller.view.edge_renderer.set_hovered_mid_edge(
                hovered_marker.get("edge_id")
            )
        else:
            controller.view.edge_renderer.set_hovered_mid_edge(None)
        if hasattr(controller.view, "edge_renderer"):
            hit_width = controller._get_edge_hit_width_canvas()
            edge_info = controller.view.edge_renderer.get_edge_at_pos(
                pos_canvas,
                hit_width,
            )
            edge_id = edge_info.get("edge_id") if edge_info else None
            controller.view.edge_renderer.set_hovered_edge(edge_id)
    except Exception:
        pass


def _update_element_hover(controller, event) -> None:
    try:
        mouse_pos = controller.view.map_widget_to_canvas(event.position())
        element_under_cursor = (
            controller.element_controller._find_element_at_point(mouse_pos)
            if controller.element_controller
            else None
        )
        new_hover_id = getattr(element_under_cursor, "id", None) if element_under_cursor else None
        if new_hover_id != controller.hover_element_id:
            controller.hover_element_id = new_hover_id
            controller.update_view()
    except Exception:
        pass
