import logging

from PySide6.QtCore import QCoreApplication

from screen_selector.cv.widgets import overlay as overlay_widget
from screen_selector.cv.processing import (
    image_processor as ip_image_processor,
)
from screen_selector.cv.utils.source_image_guard import real_source_pixmap

logger = logging.getLogger(__name__)


def init_full_image_processor(panel):
    # ImageProcessor keeps the full mask/contours for explicit segment selection.
    # It writes the data directly to panel._full_image_*.
    panel._full_image_processor = ip_image_processor.ImageProcessor(panel)
    # last_* is the "current result" of processing (for the selected ROI or extracted segment).
    panel.last_mask = None
    panel.last_contours = None
    panel.last_detections = None
    panel.last_elements = None
    panel.last_values = None
    panel.last_text = None
    panel._last_result_frame = None
    panel.last_roi = None
    panel.last_roi_rect = None
    panel._last_roi_input_token = {}
    panel._last_roi_shape_mask = None
    panel._last_execution_recipe_graph = {}
    panel._last_execution_recipe_hash = ""
    panel._last_applied_pipeline_json = ""
    panel._last_applied_method_flow_json = ""
    panel.pipette_active = False
    # _full_image_metrics are metrics obtained when processing the full image (needed by OCR, e.g.).
    panel._full_image_metrics = None


def update_overlay_for_roi(panel):
    # External dependency: panel.mw.canvas_view is the canvas widget.
    # It holds base_pixmap and can draw a CV overlay via set_cv_overlay/clear_cv_overlay.
    routed = overlay_widget.has_routed_roi_input(panel)
    base = None if routed else real_source_pixmap(
        panel, operation="update_overlay_for_roi", check_selected_area=False,
    )
    if routed or base is not None:
        target = None if routed else overlay_widget.canonical_overlay_target(panel)
        if not routed and target is None:
            return
        if target is not None:
            target.cv_overlay_alpha = panel.alpha_slider.value()
        if not panel.show_overlay_chk.isChecked():
            logger.debug("CVPanel.apply: overlay cleared")
            overlay_widget.clear_overlay(panel)
            return
        # mode is read for consistency with the other handlers (not used directly here),
        # but it stays as an "anchor" showing that the overlay belongs to the current algorithm.
        if target is not None:
            target.cv_overlay_stroke_width = panel.stroke_width.value()
            target.cv_overlay_fill = bool(panel.fill_overlay_chk.isChecked())
        try:
            # update_overlay is low-level drawing: it uses panel.last_mask/last_contours/last_roi_rect.
            overlay_widget.update_overlay(panel)
        except Exception as e:
            logger.warning(
                f"CVPanel._update_overlay_for_roi: overlay update failed: {e}"
            )


def clear_full_image_data(panel):
    # Resets the "Full image" mode data and the related segmentation/hover hints.
    panel._full_image_processor.clear_data()
    panel._full_image_metrics = None
    panel._suggested_roi_bboxes = []
    panel._hover_suggested_idx = None
    overlay_widget.clear_overlay(panel)


def format_metrics_label(panel, mode: str) -> str:
    """
    Formats the metrics string for the current algorithm mode.
    """
    return ip_image_processor.format_metrics_label(panel, mode)


def clear_overlay(panel):
    # Proxy for clearing the overlay on the canvas (does not touch last_* / full_image_*).
    overlay_widget.clear_overlay(panel)


def toggle_overlay(panel, checked: bool):
    # checked=True: show the overlay only if a mask already exists (panel.last_mask).
    # checked=False: always clear the overlay.
    routed = overlay_widget.has_routed_roi_input(panel)
    base = None if routed else real_source_pixmap(
        panel,
        operation="toggle_overlay",
        check_selected_area=False,
    )
    if not routed and base is None:
        return
    if checked and panel.last_mask is not None:
        overlay_widget.update_overlay(panel)
    else:
        overlay_widget.clear_overlay(panel)


def update_overlay_if_any(panel):
    # Soft update: does nothing if the overlay is off, there is no image or there is no mask.
    if not panel.show_overlay_chk.isChecked():
        return
    if panel.last_mask is None:
        return
    routed = overlay_widget.has_routed_roi_input(panel)
    base = None if routed else real_source_pixmap(
        panel,
        operation="update_overlay_if_any",
        check_selected_area=False,
    )
    if not routed and base is None:
        return
    overlay_widget.update_overlay(panel)


def pick_overlay_color(panel):
    # External dependency: QColorDialog. After a color is chosen, update the overlay (if enabled).
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog

    col = QColorDialog.getColor(
        QColor(
            panel.color_r.value(),
            panel.color_g.value(),
            panel.color_b.value(),
            panel.alpha_slider.value(),
        ),
        panel,
        QCoreApplication.translate("CVPanelOverlay", "Выбор цвета overlay"),
    )
    if not col.isValid():
        return
    panel.color_r.setValue(col.red())
    panel.color_g.setValue(col.green())
    panel.color_b.setValue(col.blue())
    update_overlay_if_any(panel)


def edit_segment_colors(panel):
    # Used for the "color per segment" mode when saving/adding segments.
    # Saves the choice in panel._segment_colors (contour index -> QColor).
    if not panel.last_contours:
        return
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog

    base_color = QColor(
        panel.color_r.value(),
        panel.color_g.value(),
        panel.color_b.value(),
        panel.alpha_slider.value(),
    )
    for i, _ in enumerate(panel.last_contours):
        try:
            title_template = QCoreApplication.translate(
                "CVPanelOverlay", "Цвет сегмента {i}"
            )
            col = QColorDialog.getColor(base_color, panel, title_template.format(i=i))
        except Exception as exc:
            logger.debug(
                "CVPanel overlay: failed to open segment color dialog for idx=%s: %s",
                i,
                exc,
            )
            col = base_color
        try:
            if col and hasattr(col, "isValid") and col.isValid():
                panel._segment_colors[i] = col
        except Exception as exc:
            logger.debug(
                "CVPanel overlay: failed to store segment color for idx=%s: %s",
                i,
                exc,
            )
