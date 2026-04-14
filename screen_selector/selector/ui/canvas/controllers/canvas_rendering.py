from __future__ import annotations

import logging

from PySide6.QtCore import QRectF

from screen_selector.shared.enums import InteractionMode

logger = logging.getLogger(__name__)


def get_edge_hit_width_canvas(controller) -> float:
    base = 3.0
    try:
        settings_manager = getattr(controller.main_window_logic, "settings_manager", None)
        if settings_manager:
            base = float(
                settings_manager.get_setting(
                    "selection.geometry.path_hit_width",
                    base,
                    expected_type=float,
                )
            )
    except Exception:
        base = 3.0

    scale = 1.0
    if controller.view and getattr(controller.view, "scale_factor", 0) != 0:
        scale = float(controller.view.scale_factor)

    fixed = True
    try:
        if controller.view and hasattr(controller.view, "edge_renderer"):
            fixed = bool(controller.view.edge_renderer.style.fixed_thickness)
    except Exception:
        fixed = True

    return base / scale if fixed and scale else base


def edge_focus_enabled(controller) -> bool:
    try:
        settings_manager = getattr(controller.main_window_logic, "settings_manager", None)
        if settings_manager:
            return bool(
                settings_manager.get_setting(
                    "selection.edges.focus_mode", False, expected_type=bool
                )
            )
    except Exception:
        return False
    return False


def edge_focus_id(controller, selected_id: str | None) -> str | None:
    if selected_id:
        return selected_id
    if controller.hover_element_id:
        return controller.hover_element_id
    if (
        controller.edge_controller
        and controller.edge_controller.is_dragging_edge
        and controller.edge_controller.drag_edge_start_element_id
    ):
        return controller.edge_controller.drag_edge_start_element_id
    return None


def _build_temp_element_payload(controller):
    if not controller.element_controller:
        return None

    if (
        controller.mode in [InteractionMode.CREATE, InteractionMode.CREATE_ELLIPSE]
        and controller.element_controller.is_creating_element
        and controller.element_controller.start_point
        and controller.element_controller.current_point
    ):
        temp_rect = QRectF(
            controller.element_controller.start_point,
            controller.element_controller.current_point,
        ).normalized()
        try:
            settings_manager = controller.main_window_logic.settings_manager
            min_w = int(
                settings_manager.get_setting(
                    "selection.min_width", 1, expected_type=int
                )
            )
            min_h = int(
                settings_manager.get_setting(
                    "selection.min_height", 1, expected_type=int
                )
            )
        except Exception:
            min_w, min_h = 1, 1
        if temp_rect.width() >= min_w and temp_rect.height() >= min_h:
            return {
                "type": (
                    "ellipse"
                    if controller.mode == InteractionMode.CREATE_ELLIPSE
                    else "rect"
                ),
                "rect": temp_rect,
            }
        return None

    if (
        controller.mode == InteractionMode.CREATE_POLYGON
        and controller.element_controller.is_creating_polygon
    ):
        return {
            "type": "polygon",
            "points": [p for p in controller.element_controller.polygon_points],
            "preview": controller.element_controller.polygon_preview_point,
        }

    if (
        controller.mode == InteractionMode.CREATE_LASSO
        and controller.element_controller.is_creating_lasso
    ):
        points = [p for p in controller.element_controller.lasso_points]
        payload = {"type": "path", "points": points}
        if (
            getattr(controller.element_controller, "lasso_snap_to_start", False)
            and len(points) >= 2
        ):
            payload["points"] = points + [points[0]]
            payload["closure_hint"] = True
            payload["hint_point"] = points[0]
        return payload

    return None


def update_view(controller) -> None:
    """Собирает данные отрисовки и передает их в CanvasWidgetView."""
    if not controller.view:
        logger.error("CanvasController.update_view() вызван без self.view")
        return

    elements_data_dict = controller.elements_cache

    selected_id = None
    if controller.graph_manager and hasattr(controller.graph_manager, "selected_element_id"):
        selected_id = controller.graph_manager.selected_element_id

    if (
        controller.edge_controller
        and hasattr(controller.edge_controller, "is_dragging_edge")
        and controller.edge_controller.is_dragging_edge
    ):
        source_node_id_for_highlight = getattr(
            controller.edge_controller, "drag_edge_start_element_id", None
        )
    else:
        source_node_id_for_highlight = controller.hover_element_id

    edges_list = []
    if (
        controller.graph_manager
        and hasattr(controller.graph_manager, "edge_objects")
        and isinstance(controller.graph_manager.edge_objects, dict)
    ):
        edges_list = list(controller.graph_manager.edge_objects.values())
    else:
        logger.warning(
            "CanvasController: GraphManager.edge_objects не найден или не словарь. Ребра не будут отрисованы."
        )

    if edges_list and edge_focus_enabled(controller):
        focus_id = edge_focus_id(controller, selected_id)
        if focus_id:
            edges_list = [
                edge
                for edge in edges_list
                if edge.source_element_id == focus_id or edge.target_element_id == focus_id
            ]

    temp_edge_payload = None
    if (
        controller.edge_controller
        and controller.edge_controller.is_dragging_edge
        and controller.edge_controller.drag_edge_start_pos
    ):
        temp_edge_payload = (
            controller.edge_controller.drag_edge_start_pos,
            controller.current_mouse_pos,
        )

    resize_handles_payload = None
    if (
        controller.mode == InteractionMode.RESIZE
        and selected_id
        and controller.element_controller
        and hasattr(controller.element_controller, "get_resize_handles_rects")
    ):
        resize_handles_payload = controller.element_controller.get_resize_handles_rects(
            selected_id
        )

    edge_paths_payload = None
    try:
        if edges_list and controller.view and hasattr(controller.view, "edge_renderer"):
            layout = controller.edge_layout_engine.compute(
                edges_list,
                elements_data_dict,
                controller.view.edge_renderer.style,
                getattr(controller.view, "scale_factor", 1.0),
            )
            edge_paths_payload = layout.edge_paths
    except Exception:
        edge_paths_payload = None

    controller.view.update_render_data(
        elements=elements_data_dict,
        selected_id=selected_id,
        source_node_id=source_node_id_for_highlight,
        edges=edges_list,
        edge_paths=edge_paths_payload,
        temp_edge=temp_edge_payload,
        control_points=None,
        temp_element=_build_temp_element_payload(controller),
        resize_handles_data=resize_handles_payload,
    )
    controller.view.update()
