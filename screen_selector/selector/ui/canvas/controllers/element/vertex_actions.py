from __future__ import annotations

from PySide6.QtCore import QPointF

from .geometry_utils import compute_bbox
from .vertex_edit_controller import (
    delete_vertex,
    insert_vertex_on_nearest_edge as insert_vertex_on_edge_geometry,
)


def delete_active_vertex(controller) -> None:
    if not hasattr(controller, "active_vertex_index") or controller.active_vertex_index is None:
        return
    if not controller.element_being_resized_id:
        controller.element_being_resized_id = controller.selection_manager.selected_element_id

    element = controller.elements_cache.get(controller.element_being_resized_id)
    if not element or getattr(element, "geometry_type", "rect") not in ["polygon", "path"]:
        return

    points = list(getattr(element, "geometry_data", []))
    new_points, bbox = delete_vertex(points, controller.active_vertex_index)
    setattr(element, "geometry_data", new_points)
    element.x1, element.y1, element.x2, element.y2 = bbox
    controller.active_vertex_index = None
    controller.canvas_controller.update_view()


def insert_vertex_on_nearest_edge(controller, element, pos: QPointF) -> None:
    points = list(getattr(element, "geometry_data", []))
    new_points, insert_index, bbox = insert_vertex_on_edge_geometry(points, pos)
    setattr(element, "geometry_data", new_points)
    element.x1, element.y1, element.x2, element.y2 = bbox
    if insert_index is not None:
        controller.active_vertex_index = insert_index
    controller.canvas_controller.update_view()


def nudge_active_vertex(controller, dx: int, dy: int) -> None:
    if controller.active_vertex_index is None:
        return

    element_id = controller.element_being_resized_id or controller.selection_manager.selected_element_id
    element = controller.elements_cache.get(element_id)
    if not element or getattr(element, "geometry_type", "rect") not in ["polygon", "path"]:
        return

    points = list(getattr(element, "geometry_data", []))
    index = int(controller.active_vertex_index)
    if index < 0 or index >= len(points):
        return

    x, y = points[index]
    new_x = float(x) + float(dx)
    new_y = float(y) + float(dy)
    if controller.snap_to_grid and controller.grid_size > 0:
        grid = float(controller.grid_size)
        new_x = round(new_x / grid) * grid
        new_y = round(new_y / grid) * grid
    points[index] = (new_x, new_y)
    setattr(element, "geometry_data", points)
    element.x1, element.y1, element.x2, element.y2 = compute_bbox(points)
    controller.canvas_controller.update_view()


def focus_next_vertex(controller) -> None:
    element = _selected_polygon_element(controller)
    if not element:
        return

    points = getattr(element, "geometry_data", [])
    if not points:
        return
    current = controller.active_vertex_index or 0
    controller.active_vertex_index = (current + 1) % len(points)
    controller.canvas_controller.update_view()


def focus_prev_vertex(controller) -> None:
    element = _selected_polygon_element(controller)
    if not element:
        return

    points = getattr(element, "geometry_data", [])
    if not points:
        return
    current = controller.active_vertex_index or 0
    controller.active_vertex_index = (current - 1) % len(points)
    controller.canvas_controller.update_view()


def toggle_snap_to_grid(controller) -> None:
    controller.snap_to_grid = not bool(controller.snap_to_grid)


def set_grid_size(controller, size: int) -> None:
    try:
        new_size = int(size)
    except Exception:
        new_size = controller.grid_size
    controller.grid_size = max(1, new_size)


def _selected_polygon_element(controller):
    element_id = controller.selection_manager.selected_element_id
    element = controller.elements_cache.get(element_id)
    if not element or getattr(element, "geometry_type", "rect") not in ["polygon", "path"]:
        return None
    return element
