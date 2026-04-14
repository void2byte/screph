from typing import Optional, Tuple

import cv2
import numpy as np
from PySide6.QtCore import QTimer, QRectF, Qt
from PySide6.QtGui import QPixmap
import logging

from settings_modules.settings_manager import SettingsManager
from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    restore_algo_mode_selection,
    snapshot_algo_mode_selection,
    set_current_algo_mode,
)
from screen_selector.cv.processing import run_mode_frame
from screen_selector.cv.utils import qimage_to_numpy_bgr
from screen_selector.cv.utils.roi import numpy_mask_to_qimage
from .auto_mode import select_method
from .selection import find_indices_at_point
from screen_selector.cv.panel.overlay_selection import (
    render_roi_overlay,
)
from screen_selector.selector.domain.models import ScreenElement, ElementType

logger = logging.getLogger(__name__)


def _get_settings(panel) -> dict:
    sm = getattr(panel.mw, "settings_manager", None) or SettingsManager.instance()
    settings = sm.get_setting("cv.cursor_pick", {}, expected_type=dict) if sm else {}
    return settings


def _ensure_state(panel):
    if hasattr(panel, "_cursor_pick_state"):
        return panel._cursor_pick_state
    state = {
        "last_pos": None,
        "last_move_ts": 0,
        "hover_timer": None,
        "key_active": False,
    }
    panel._cursor_pick_state = state
    return state


def _key_from_text(text: str) -> Optional[int]:
    if not text:
        return None
    t = text.strip().upper()
    if t in {"ALT", "ALTGR"}:
        return int(Qt.Key.Key_Alt)
    if t in {"SHIFT"}:
        return int(Qt.Key.Key_Shift)
    if t in {"CTRL", "CONTROL"}:
        return int(Qt.Key.Key_Control)
    if t in {"SPACE"}:
        return int(Qt.Key.Key_Space)
    if t.startswith("F") and t[1:].isdigit():
        key_name = f"Key_F{int(t[1:])}"
        key = getattr(Qt.Key, key_name, None)
        return int(key) if key is not None else None
    if len(t) == 1 and "A" <= t <= "Z":
        key = getattr(Qt.Key, f"Key_{t}", None)
        return int(key) if key is not None else None
    return None


def _is_cursor_mode(panel) -> bool:
    return get_current_algo_mode_key(panel) == "Под курсором"


def init(panel) -> None:
    state = _ensure_state(panel)
    if state.get("hover_timer") is None:
        timer = QTimer(panel)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: _on_hover_timeout(panel))
        state["hover_timer"] = timer
    try:
        panel.mw.installEventFilter(panel)
        logger.info("cursor_pick: event filter installed")
    except Exception:
        logger.info("cursor_pick: event filter install failed")
        pass
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app:
            app.installEventFilter(panel)
            logger.info("cursor_pick: app event filter installed")
    except Exception:
        logger.info("cursor_pick: app event filter install failed")
        pass


def handle_key_event(panel, event) -> bool:
    settings = _get_settings(panel)
    if not settings or not settings.get("enabled", False):
        return False
    if not settings.get("trigger_on_key", True):
        return False
    key_text = settings.get("trigger_key", "Alt")
    key = _key_from_text(key_text)
    if key is None:
        logger.debug("cursor_pick: unknown key '%s'", key_text)
        return False
    if event.type() == event.Type.KeyPress and int(event.key()) == key:
        state = _ensure_state(panel)
        state["key_active"] = True
        pos = state.get("last_pos")
        if pos is None:
            logger.debug("cursor_pick: no last_pos on key press")
            return False
        logger.info("cursor_pick: key press trigger at %s", pos)
        run_under_cursor(panel, pos[0], pos[1])
        return True
    if event.type() == event.Type.KeyRelease and int(event.key()) == key:
        state = _ensure_state(panel)
        state["key_active"] = False
        logger.debug("cursor_pick: key release")
        return True
    return False


def handle_hover(panel, pos_x: int, pos_y: int) -> bool:
    settings = _get_settings(panel)
    if not settings or not settings.get("enabled", False):
        return False
    if not _is_cursor_mode(panel):
        logger.debug(
            "cursor_pick: hover ignored, mode=%s", get_current_algo_mode_key(panel)
        )
        return False
    state = _ensure_state(panel)
    if not state.get("logged_hover", False):
        logger.info("cursor_pick: hover received")
        state["logged_hover"] = True
    prev_pos = state.get("last_pos")
    state["last_pos"] = (pos_x, pos_y)
    if settings.get("trigger_on_hover", True):
        still_px = int(settings.get("hover_still_px", 4))
        if prev_pos is not None:
            dx = abs(pos_x - prev_pos[0])
            dy = abs(pos_y - prev_pos[1])
            if dx <= still_px and dy <= still_px:
                if state.get("hover_timer") and state["hover_timer"].isActive():
                    return False
        timer: QTimer = state.get("hover_timer")
        if timer is None:
            return False
        timer.stop()
        timer.start(int(settings.get("hover_delay_ms", 700)))
    if settings.get("trigger_on_key", True) and state.get("key_active"):
        run_under_cursor(panel, pos_x, pos_y)
        return True
    if getattr(panel, "_cursor_pick_pending", False):
        contours = getattr(panel, "_cursor_pick_contours", None)
        roi_rect = getattr(panel, "_cursor_pick_roi_rect", None)
        if contours is not None and roi_rect is not None:
            indices = find_indices_at_point(contours, roi_rect, (pos_x, pos_y))
            hover_idx = indices[0] if indices else None
            if hover_idx != getattr(panel, "_cursor_pick_hover_idx", None):
                panel._cursor_pick_hover_idx = hover_idx
                render_roi_overlay(
                    panel,
                    getattr(panel, "last_roi_rect", None),
                    getattr(panel, "last_mask", None),
                    contours,
                    hover_idx=hover_idx,
                )
    return False


def _on_hover_timeout(panel) -> None:
    settings = _get_settings(panel)
    if not settings or not settings.get("enabled", False):
        return
    if not _is_cursor_mode(panel):
        return
    state = _ensure_state(panel)
    pos = state.get("last_pos")
    if not pos:
        return
    logger.info("cursor_pick: hover trigger at %s", pos)
    run_under_cursor(panel, pos[0], pos[1])


def _get_base_image(panel) -> Optional[np.ndarray]:
    base = getattr(panel.mw.canvas_view, "base_pixmap", None)
    if base is None:
        return None
    try:
        qimg = base.toImage()
    except Exception:
        return None
    return qimage_to_numpy_bgr(qimg)


def _clip_roi(
    x: int, y: int, size: int, width: int, height: int
) -> Tuple[int, int, int, int]:
    half = int(size / 2)
    x1 = max(0, x - half)
    y1 = max(0, y - half)
    x2 = min(width, x + half)
    y2 = min(height, y + half)
    if x2 <= x1:
        x2 = min(width, x1 + 1)
    if y2 <= y1:
        y2 = min(height, y1 + 1)
    return x1, y1, x2, y2


def _set_mode(panel, mode_text: str) -> Optional[dict]:
    prev = snapshot_algo_mode_selection(panel)
    if not set_current_algo_mode(panel, mode_text, emit_signal=False):
        return None
    return prev


def _create_element_from_roi(
    panel, contour, roi_rect: QRectF, rgba: np.ndarray
) -> Optional[str]:
    gm = getattr(panel.mw, "selection_manager", None)
    if gm is None:
        return None
    try:
        geometry_mode = "rect"
        if hasattr(panel, "segment_geometry_box"):
            try:
                geometry_mode = panel.segment_geometry_box.currentData() or "rect"
            except Exception:
                geometry_mode = "rect"
        name = "CVSegment"
        if str(getattr(panel, "_cursor_pick_last_method", "")).strip() == "Text / OCR":
            name = "OCRWord"
        x_offset = int(roi_rect.x())
        y_offset = int(roi_rect.y())
        contour_global = contour.copy()
        contour_global[:, 0, 0] += x_offset
        contour_global[:, 0, 1] += y_offset
        x, y, w, h = cv2.boundingRect(contour_global)
        elem = None
        if geometry_mode == "polygon":
            approx = cv2.approxPolyDP(contour_global, 2.0, True)
            pts = [(int(p[0][0]), int(p[0][1])) for p in approx]
            if len(pts) >= 3:
                xs = [px for px, py in pts]
                ys = [py for px, py in pts]
                elem = ScreenElement(
                    x1=min(xs),
                    y1=min(ys),
                    x2=max(xs),
                    y2=max(ys),
                    name=name,
                    element_type=ElementType.GENERIC,
                )
                setattr(elem, "geometry_type", "polygon")
                setattr(elem, "geometry_data", pts)
        if elem is None:
            elem = ScreenElement(
                x1=int(x),
                y1=int(y),
                x2=int(x + w),
                y2=int(y + h),
                name=name,
                element_type=ElementType.GENERIC,
            )
        try:
            text = str(panel.last_metrics.get("ocr_text", "")).strip()
            if text:
                setattr(elem, "ocr_text", text)
        except Exception:
            pass
        try:
            conf = panel.last_metrics.get("ocr_confidence", None)
            if conf is not None:
                setattr(elem, "ocr_confidence", conf)
        except Exception:
            pass
        elem_id = gm.add_element(elem)
        canvas = getattr(panel.mw, "canvas_controller", None)
        try:
            if canvas is not None:
                canvas.add_element(elem, skip_signal=False)
        except Exception:
            pass
        try:
            gm.select_element(elem_id)
        except Exception:
            pass
        try:
            panel._segment_extractor._last_element_id = elem_id
            panel._segment_extractor._create_segment_initial_view(elem, elem_id, rgba)
        except Exception:
            pass
        try:
            if hasattr(panel.mw, "selection_coordinator"):
                panel.mw.selection_coordinator.info.refresh_element_tree()
                panel.mw.selection_coordinator.info.update_for_new_selection(elem_id)
                panel.mw.mark_dirty()
        except Exception:
            pass
        try:
            if hasattr(panel.mw, "canvas_controller") and hasattr(
                panel.mw.canvas_controller, "voice_annotation_requested_on_canvas"
            ):
                panel.mw.canvas_controller.voice_annotation_requested_on_canvas.emit(
                    elem_id
                )
        except Exception:
            pass
        return elem_id
    except Exception:
        return None


def handle_click(panel, pos_x: int, pos_y: int, ctrl_pressed: bool = False) -> bool:
    settings = _get_settings(panel)
    if not settings or not settings.get("enabled", False):
        return False
    if not _is_cursor_mode(panel):
        return False
    contours = getattr(panel, "_cursor_pick_contours", None)
    roi_rect = getattr(panel, "_cursor_pick_roi_rect", None)
    if contours is None or roi_rect is None:
        return False
    indices = find_indices_at_point(contours, roi_rect, (pos_x, pos_y))
    if not indices:
        return False
    roi = getattr(panel, "last_roi", None)
    if roi is None:
        return False
    idx = indices[0]
    selected_contours = [contours[idx]]
    new_mask = np.zeros((roi.shape[0], roi.shape[1]), dtype=np.uint8)
    cv2.drawContours(new_mask, selected_contours, -1, 255, -1)
    panel.last_mask = new_mask
    panel.last_contours = selected_contours
    panel._cursor_pick_pending = False
    try:
        panel.metrics_label.setText(panel.tr("Контур выбран"))
    except Exception:
        pass
    try:
        panel.result_ready.emit(
            {"mask": panel.last_mask, "contours": panel.last_contours}
        )
    except Exception:
        pass
    try:
        panel._update_overlay_for_roi()
    except Exception:
        pass
    try:
        if roi.ndim == 3 and roi.shape[2] == 3:
            b, g, r = cv2.split(roi)
            rgba = cv2.merge([r, g, b, panel.last_mask])
        elif roi.ndim == 2:
            gray = roi
            rgba = cv2.merge([gray, gray, gray, panel.last_mask])
        else:
            rgba = None
        if rgba is not None:
            _create_element_from_roi(panel, selected_contours[0], roi_rect, rgba)
    except Exception:
        pass
    logger.info("cursor_pick: contour selected by click")
    return True


def run_under_cursor(panel, pos_x: int, pos_y: int) -> None:
    settings = _get_settings(panel)
    if not settings or not settings.get("enabled", False):
        return
    if not _is_cursor_mode(panel):
        logger.debug("cursor_pick: run blocked, mode=%s", get_current_algo_mode_key(panel))
        return
    base_img = _get_base_image(panel)
    if base_img is None:
        logger.info("cursor_pick: base image missing")
        return
    h, w = base_img.shape[:2]
    roi_size = int(settings.get("roi_size", 140))
    roi_max = int(settings.get("roi_max_size", 240))
    sizes = [roi_size]
    if roi_max > roi_size:
        sizes.append(roi_max)
    method = settings.get("method", "Edges")
    auto_method = bool(settings.get("auto_method", True))
    for size in sizes:
        x1, y1, x2, y2 = _clip_roi(pos_x, pos_y, size, w, h)
        roi = base_img[y1:y2, x1:x2]
        if roi.size == 0:
            continue
        mode_text = select_method(roi) if auto_method else method
        logger.info("cursor_pick: selected method=%s size=%s", mode_text, size)
        panel._cursor_pick_last_method = mode_text
        prev_idx = _set_mode(panel, mode_text)
        try:
            frame = run_mode_frame(panel, roi)
        finally:
            if prev_idx is not None:
                restore_algo_mode_selection(panel, prev_idx, emit_signal=False)
        contours = frame.contours or []
        if frame.mask is None and not contours:
            logger.info("cursor_pick: empty result for size=%s", size)
            continue
        roi_rect = QRectF(x1, y1, x2 - x1, y2 - y1)
        indices = find_indices_at_point(contours, roi_rect, (pos_x, pos_y))
        panel._cursor_pick_contours = contours
        panel._cursor_pick_roi_rect = roi_rect
        panel._cursor_pick_pending = len(indices) > 1
        panel._cursor_pick_hover_idx = None
        if len(indices) == 1:
            selected_contours = [contours[indices[0]]]
            new_mask = np.zeros((roi.shape[0], roi.shape[1]), dtype=np.uint8)
            cv2.drawContours(new_mask, selected_contours, -1, 255, -1)
            panel.last_mask = new_mask
            panel.last_contours = selected_contours
        else:
            panel.last_mask = frame.mask
            panel.last_contours = contours
        panel.last_roi = roi
        panel.last_roi_rect = roi_rect
        panel.last_metrics = dict(frame.metrics or {})
        try:
            preview_qimg = frame.preview_qimg
            if preview_qimg is None and panel.last_mask is not None:
                preview_qimg = numpy_mask_to_qimage(panel.last_mask)
            if preview_qimg is not None:
                pixmap = QPixmap.fromImage(preview_qimg).scaled(
                    panel.preview.width() or 400,
                    panel.preview.height() or 300,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                panel.preview.setPixmap(pixmap)
        except Exception:
            pass
        try:
            count = len(panel.last_contours) if panel.last_contours else 0
            if panel._cursor_pick_pending:
                panel.metrics_label.setText(
                    panel.tr("Выберите объект кликом. Контуров: %1").replace(
                        "%1", str(count)
                    )
                )
            else:
                panel.metrics_label.setText(
                    panel.tr("Контуров: %1").replace("%1", str(count))
                )
        except Exception:
            pass
        try:
            panel.result_ready.emit(
                {"mask": panel.last_mask, "contours": panel.last_contours}
            )
        except Exception:
            pass
        try:
            panel._update_overlay_for_roi()
        except Exception:
            pass
        return
