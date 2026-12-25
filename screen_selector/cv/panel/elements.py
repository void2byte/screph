"""
Logic for converting CV contours into interface elements (ScreenElement).
"""

import logging

import cv2

from screen_selector.selector.domain.models import ElementType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.cv.utils.selection_context_guard import (
    require_current_selection_context,
)


logger = logging.getLogger(__name__)


def _add_element(panel, element) -> str | None:
    """Route CV-created elements through the canonical canvas boundary."""

    canvas = getattr(panel.mw, "canvas_controller", None)
    creator = getattr(canvas, "create_element", None)
    if callable(creator):
        return creator(element, skip_signal=False)
    selection_manager = getattr(panel.mw, "selection_manager", None)
    add_element = getattr(selection_manager, "add_element", None)
    if callable(add_element):
        return add_element(element)
    return None


def add_elements(panel):
    """
    Adds elements to the canvas based on the latest segmentation result.
    """
    if not require_current_selection_context(
        panel,
        operation="add_cv_elements",
        show_dialog=True,
    ):
        return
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
            _add_element(panel, elem)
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
                _add_element(panel, elem)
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
                _add_element(panel, elem)
    if hasattr(panel.mw, "info_panel_controller"):
        panel.mw.info_panel_controller.refresh_element_tree()
    if hasattr(panel.mw, "canvas_controller"):
        panel.mw.canvas_controller.update_view()
    if getattr(panel.mw, "project_undo_service", None) is None:
        mark_dirty = getattr(panel.mw, "mark_dirty", None)
        if callable(mark_dirty):
            mark_dirty()
    try:
        panel.mw.set_mode("resize")
        subject = getattr(
            getattr(panel.mw, "canvas_controller", None), "selection_subject", None
        )
        if getattr(subject, "kind", None) is not None and getattr(subject, "id", None):
            return
        if panel.last_contours:
            elements = getattr(panel.mw.selection_manager, "elements", {})
            last = next(reversed(elements), None) if elements else None
            if last:
                panel.mw.canvas_controller.set_selection_subject(
                    SelectionSubject.element(last)
                )
                if hasattr(panel.mw, "info_panel_controller"):
                    panel.mw.info_panel_controller.refresh_element_tree()
    except Exception as exc:
        logger.debug(
            "CVPanel elements: failed to switch into resize/select newly added element: %s",
            exc,
        )
