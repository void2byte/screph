import logging

import cv2
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from screen_selector.cv.methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
)
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.segmentation import SegmentNotificationService

logger = logging.getLogger(__name__)


def _get_canvas_base_image(panel):
    base = getattr(panel.mw.canvas_view, "base_pixmap", None)
    if base is None or base.isNull():
        return None

    from screen_selector.cv.utils import qimage_to_numpy_bgr

    full_img = qimage_to_numpy_bgr(base.toImage())
    if full_img is None:
        return None
    return full_img


def _apply_point_prompt_frame(panel, full_img, frame: CVFrame, *, mode_label: str) -> bool:
    if frame.mask is None:
        return False

    panel.last_mask = frame.mask
    panel.last_contours = frame.contours
    panel.last_metrics = dict(frame.metrics or {})

    from PySide6.QtCore import QRectF

    h, w = full_img.shape[:2]
    panel.last_roi = full_img
    panel.last_roi_rect = QRectF(0, 0, w, h)

    try:
        panel._full_image_processor.store_full_mask(frame.mask, frame.contours, mode_label)
    except Exception:
        pass

    try:
        if frame.preview_qimg is not None:
            pixmap = QPixmap.fromImage(frame.preview_qimg).scaled(
                panel.preview.width() or 400,
                panel.preview.height() or 300,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            panel.preview.setPixmap(pixmap)
    except Exception:
        pass

    try:
        pixels = frame.metrics.get("mask_pixels", 0)
        panel.metrics_label.setText(
            panel.tr("%1: объект выделен (%2 px)")
            .replace("%1", str(mode_label or "Point prompt"))
            .replace("%2", str(pixels))
        )
    except Exception:
        pass

    try:
        panel.result_ready.emit({"mask": panel.last_mask, "contours": panel.last_contours})
    except Exception:
        pass

    try:
        panel._update_overlay_for_roi()
    except Exception:
        pass

    try:
        if frame.contours and len(frame.contours) > 0:
            contour = frame.contours[0]
            roi_rect = panel.last_roi_rect
            if full_img.ndim == 3 and full_img.shape[2] == 3:
                b, g, r = cv2.split(full_img)
                rgba = cv2.merge([r, g, b, frame.mask])
            else:
                rgba = cv2.merge([full_img, full_img, full_img, frame.mask])

            from screen_selector.cv.cursor_pick.pipeline import _create_element_from_roi

            _create_element_from_roi(panel, contour, roi_rect, rgba)
    except Exception as exc:
        logger.debug("Point prompt: element creation failed: %s", exc)
    return True


def _active_advanced_method_flow_uses_point_prompt(panel) -> bool:
    try:
        editor = getattr(panel, "pipeline_editor", None)
        if editor is None:
            return False
        is_selected = getattr(editor, "is_advanced_runtime_selected", None)
        if not callable(is_selected) or not bool(is_selected()):
            return False
        get_spec = getattr(editor, "get_runtime_graph_spec", None)
        if not callable(get_spec):
            return False
        spec = get_spec()
        if spec is None:
            return False
        return any(
            bool(getattr(node, "enabled", True))
            and str(getattr(node, "node_type", "") or "") == "source_point_prompt"
            for node in (getattr(spec, "nodes", None) or [])
        )
    except Exception:
        return False


def _try_pipeline_point_prompt(panel, pos_x: int, pos_y: int) -> bool:
    if get_current_algo_mode_key(panel) != "Pipeline":
        return False
    if not _active_advanced_method_flow_uses_point_prompt(panel):
        return False

    full_img = _get_canvas_base_image(panel)
    if full_img is None:
        return False

    try:
        from screen_selector.cv.pipeline.facade import run_pipeline_frame

        frame = run_pipeline_frame(
            panel,
            full_img,
            point_prompt=(int(pos_x), int(pos_y)),
        )
    except Exception as exc:
        logger.exception("Pipeline point prompt failed: %s", exc)
        return False

    if str(frame.metrics.get("runtime") or "") != "advanced_method_flow":
        return False
    if frame.metrics.get("error"):
        logger.info(
            "Pipeline point prompt is not executable yet: %s",
            frame.metrics.get("error"),
        )
        return False
    if not _apply_point_prompt_frame(
        panel,
        full_img,
        frame,
        mode_label="Pipeline point flow",
    ):
        return False

    logger.info(
        "Point prompt: advanced pipeline method flow executed at (%s, %s)",
        pos_x,
        pos_y,
    )
    return True


def _try_point_prompt(panel, pos_x: int, pos_y: int) -> bool:
    """Run point-prompt segmentation if the selected method supports it."""
    mode = get_current_algo_mode_key(panel)
    if mode == "Pipeline":
        return _try_pipeline_point_prompt(panel, pos_x, pos_y)

    try:
        from screen_selector.cv.methods.core.registry import get_method

        method = get_method(mode)
        if method is None or not getattr(method, "supports_point_prompt", False):
            return False
    except Exception:
        return False

    full_img = _get_canvas_base_image(panel)
    if full_img is None:
        return False

    params = {}
    if hasattr(panel, "method_params_editor") and panel.method_params_editor:
        try:
            panel.method_params_editor.set_mode(mode)
            params = panel.method_params_editor.get_params()
        except Exception:
            params = {}

    try:
        frame = CVFrame.from_roi_image(full_img)
        frame.set_point_prompt(pos_x, pos_y)
        frame = method.run_node(
            frame,
            params,
            context=CVExecutionContext(
                mode=CVExecutionMode.POINT_PROMPT,
                panel=panel,
            ),
        )
    except Exception as exc:
        logger.exception("Point prompt failed: %s", exc)
        return False

    if not _apply_point_prompt_frame(panel, full_img, frame, mode_label=mode):
        return False

    logger.info("Point prompt: object segmented at (%s, %s) via %s", pos_x, pos_y, mode)
    return True


def handle_canvas_click(panel, pos_x: int, pos_y: int, ctrl_pressed: bool = False) -> bool:
    if not panel.is_segment_click_mode():
        logger.debug(
            "CVPanel.handle_canvas_click: click mode inactive (pos=%s,%s, mode=%s)",
            pos_x,
            pos_y,
            get_current_algo_mode_key(panel),
        )
        return False

    if not ctrl_pressed and _try_point_prompt(panel, pos_x, pos_y):
        return True

    try:
        handler = panel._segment_click_handler
        extractor = panel._segment_extractor
        if handler.handle_click(pos_x, pos_y, ctrl_pressed=ctrl_pressed):
            selected_indices = handler.selected_segment_indices
            idx = handler.selected_segment_idx
            logger.debug(
                "CVPanel.handle_canvas_click: handler returned True, selected index %s",
                idx,
            )
            if not selected_indices:
                try:
                    from screen_selector.cv.segmentation.segment_extractor import (
                        update_suggested_roi_overlay,
                    )

                    update_suggested_roi_overlay(panel)
                except Exception:
                    pass
                return True
            mode = get_current_algo_mode_key(panel)
            if ctrl_pressed:
                try:
                    extractor.highlight_selected_segments(selected_indices)
                except Exception:
                    pass
                try:
                    count = str(len(selected_indices))
                    if mode == "Text / OCR":
                        panel.metrics_label.setText(
                            panel.tr(
                                "Выбрано слов: %1. Нажмите 'Сохранить сегменты'."
                            ).replace("%1", count)
                        )
                    else:
                        panel.metrics_label.setText(
                            panel.tr(
                                "Выбрано объектов: %1. Нажмите 'Сохранить сегменты'."
                            ).replace("%1", count)
                        )
                except Exception:
                    pass
                return True
            if len(selected_indices) > 1:
                try:
                    results = extractor.extract_multiple_segments(selected_indices)
                    success_count = sum(results)
                    logger.info(
                        "CVPanel.handle_canvas_click: extracted %d/%d segments (Ctrl+Click)",
                        success_count,
                        len(selected_indices),
                    )
                except Exception as exc:
                    logger.exception(
                        "CVPanel.handle_canvas_click: extract_multiple_segments error: %s",
                        exc,
                    )
            elif idx is not None:
                try:
                    ok = extractor.extract_and_update_panel(idx)
                    if not ok:
                        logger.warning(
                            "CVPanel.handle_canvas_click: extract_and_update_panel returned False for segment #%s",
                            idx,
                        )
                except Exception as exc:
                    logger.exception(
                        "CVPanel.handle_canvas_click: extract_and_update_panel(%s) error: %s",
                        idx,
                        exc,
                    )
            return True
        logger.info(
            "CVPanel.handle_canvas_click: click (%s,%s) did not select a segment (mode=%s)",
            pos_x,
            pos_y,
            get_current_algo_mode_key(panel),
        )
        try:
            SegmentNotificationService.show_extraction_error_toast(
                panel,
                panel.tr(
                    "Сегмент не найден. Попробуйте кликнуть ближе к объекту или применить алгоритм заново."
                ),
            )
        except Exception:
            pass
        return False
    except Exception as exc:
        logger.exception(
            "CVPanel.handle_canvas_click: canvas click handling error (pos=%s,%s): %s",
            pos_x,
            pos_y,
            exc,
        )
        return False


def handle_canvas_hover(panel, pos_x: int, pos_y: int) -> bool:
    if not panel.is_segment_click_mode():
        return False
    handler = panel._segment_click_handler
    if not handler:
        return False
    if hasattr(handler, "handle_hover"):
        return bool(handler.handle_hover(pos_x, pos_y))
    return False
