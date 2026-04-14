"""
Логика преобразования контуров CV в элементы интерфейса (ScreenElement).
"""

import logging

import cv2

from screen_selector.selector.domain.models import ElementType, ScreenElement


logger = logging.getLogger(__name__)


def add_elements(panel):
    """
    Добавляет элементы на канвас на основе последнего результата сегментации.
    """
    if not panel.last_contours or panel.last_roi_rect is None:
        return
    ox = int(panel.last_roi_rect.x())
    oy = int(panel.last_roi_rect.y())
    add_mode = panel.add_mode_box.currentData() or "polygon"
    for c in panel.last_contours:
        if add_mode == "rect":
            x, y, w, h = cv2.boundingRect(c)
            elem = ScreenElement(
                x1=ox + x,
                y1=oy + y,
                x2=ox + x + w,
                y2=oy + y + h,
                name="CVObject",
                element_type=ElementType.GENERIC,
            )
            panel.mw.selection_manager.add_element(elem)
        else:
            approx = cv2.approxPolyDP(c, 2.0, True)
            pts = [(ox + int(p[0][0]), oy + int(p[0][1])) for p in approx]
            if len(pts) >= 3:
                xs = [px for px, py in pts]
                ys = [py for px, py in pts]
                elem = ScreenElement(
                    x1=min(xs),
                    y1=min(ys),
                    x2=max(xs),
                    y2=max(ys),
                    name="CVObject",
                    element_type=ElementType.GENERIC,
                )
                setattr(elem, "geometry_type", "polygon")
                setattr(elem, "geometry_data", pts)
                panel.mw.selection_manager.add_element(elem)
            else:
                x, y, w, h = cv2.boundingRect(c)
                elem = ScreenElement(
                    x1=ox + x,
                    y1=oy + y,
                    x2=ox + x + w,
                    y2=oy + y + h,
                    name="CVObject",
                    element_type=ElementType.GENERIC,
                )
                panel.mw.selection_manager.add_element(elem)
    if hasattr(panel.mw, "info_panel_controller"):
        panel.mw.info_panel_controller.refresh_element_tree()
    if hasattr(panel.mw, "canvas_controller"):
        panel.mw.canvas_controller.update_view()
    try:
        panel.mw.set_mode("resize")
        if (
            hasattr(panel.mw.selection_manager, "selected_element_id")
            and panel.mw.selection_manager.selected_element_id
        ):
            return
        if panel.last_contours:
            last = panel.mw.selection_manager.get_last_element_id()
            if last:
                panel.mw.selection_manager.select_element(last)
                if hasattr(panel.mw, "info_panel_controller"):
                    panel.mw.info_panel_controller.refresh_element_tree()
    except Exception as exc:
        logger.debug(
            "CVPanel elements: failed to switch into resize/select newly added element: %s",
            exc,
        )
