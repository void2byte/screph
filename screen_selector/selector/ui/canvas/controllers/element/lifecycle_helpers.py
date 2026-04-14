from __future__ import annotations

import logging
import uuid
from typing import Optional

from PySide6.QtCore import QRectF

from screen_selector.selector.domain.models import Edge, EdgeType, ElementType, ScreenElement

from .creation_controller import finalize_polygon

logger = logging.getLogger(__name__)


def try_auto_assign_parent(controller, child_element: ScreenElement) -> None:
    """Пытается найти родительский элемент, который полностью содержит дочерний."""
    if not child_element or not child_element.id:
        return

    potential_parents = []
    child_rect = child_element.rect_qrectf
    for element in controller.elements_cache.values():
        if element.id == child_element.id:
            continue
        if element.rect_qrectf and element.rect_qrectf.contains(child_rect):
            potential_parents.append(element)

    if not potential_parents:
        return

    best_parent = min(potential_parents, key=lambda element: (element.width * element.height))
    logger.info(
        "ElementController: Auto-assigning parent %s for child %s",
        best_parent.id,
        child_element.id,
    )

    edge = Edge(
        source_element_id=best_parent.id,
        target_element_id=child_element.id,
        edge_type=EdgeType.HIERARCHY,
        description="",
    )
    if controller.canvas_controller and hasattr(
        controller.canvas_controller, "edge_controller"
    ):
        controller.canvas_controller.edge_controller.add_edge_programmatically(edge)
    else:
        logger.warning("ElementController: EdgeController not available for auto-parenting.")


def finish_creating_element(controller, rect: QRectF) -> Optional[ScreenElement]:
    new_element = ScreenElement(
        x1=int(rect.left()),
        y1=int(rect.top()),
        x2=int(rect.right()),
        y2=int(rect.bottom()),
        name=f"Элемент_{str(uuid.uuid4())[:4]}",
        element_type=ElementType.GENERIC,
        parent_id=None,
    )

    controller.graph_manager.add_element(new_element)

    if not new_element.id:
        logger.error(
            "ElementController: GraphManager не присвоил ID новому элементу с UUID %s",
            new_element.uuid_val,
        )
        return None

    logger.info(
        "ElementController: Завершен элемент с числовым ID %s, UUID %s",
        new_element.id,
        new_element.uuid_val,
    )
    controller.elements_cache[new_element.id] = new_element

    if controller.settings_accessor.get_auto_assign_parent():
        try_auto_assign_parent(controller, new_element)

    return new_element


def register_created_element(
    controller,
    new_element: ScreenElement | None,
    geometry_type: str,
    geometry_data=None,
) -> None:
    if not new_element:
        return

    setattr(new_element, "geometry_type", geometry_type)
    setattr(new_element, "geometry_data", geometry_data)
    controller.elements_cache[new_element.id] = new_element
    controller.element_created.emit(new_element.id)
    controller.selection_manager.select_element(new_element.id)
    controller.element_selected.emit(new_element.id)
    controller.voice_annotation_requested.emit(new_element.id)
    logger.debug(
        "ElementController: Эмитирован voice_annotation_requested для элемента %s (тип %s)",
        new_element.id,
        geometry_type,
    )


def finish_polygon_creation(controller, force_close: bool = False) -> None:
    if not controller.is_creating_polygon or len(controller.polygon_points) < 2:
        controller.is_creating_polygon = False
        controller.polygon_points = []
        controller.polygon_preview_point = None
        controller.polygon_snap_to_start = False
        return

    close_default = controller.settings_accessor.get_close_polygon_default()
    points, bbox = finalize_polygon(
        controller.polygon_points, force_close, close_default
    )
    rect = QRectF(bbox[0], bbox[1], bbox[2] - bbox[0], bbox[3] - bbox[1])
    new_element = finish_creating_element(controller, rect)
    register_created_element(controller, new_element, "polygon", points)

    controller.is_creating_polygon = False
    controller.polygon_points = []
    controller.polygon_preview_point = None
    controller.polygon_snap_to_start = False
