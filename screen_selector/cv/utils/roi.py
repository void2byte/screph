from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QImage
import numpy as np
import cv2
import logging

from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)
from screen_selector.cv.utils.source_image_guard import require_real_source_image

logger = logging.getLogger(__name__)


def qimage_to_numpy_bgr(qimg: QImage) -> np.ndarray:
    """
    Converts a QImage into a BGR numpy array.

    Args:
        qimg: QImage to convert

    Returns:
        numpy array in BGR format

    Raises:
        ValueError: if the image is empty or null
    """
    if qimg is None or qimg.isNull():
        raise ValueError("QImage is null or None")

    qimg = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
    w = qimg.width()
    h = qimg.height()

    if w <= 0 or h <= 0:
        raise ValueError(f"QImage has invalid dimensions: {w}x{h}")

    try:
        ptr = qimg.bits()
        buf = ptr.tobytes()
        arr = np.frombuffer(buf, np.uint8).reshape(h, w, 4)
    except Exception:
        try:
            size = qimg.sizeInBytes()
        except Exception:
            size = h * w * 4
        ptr = qimg.bits()
        buf = bytes(ptr[:size])
        arr = np.frombuffer(buf, np.uint8).reshape(h, w, 4)
    return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)


def numpy_mask_to_qimage(mask: np.ndarray) -> QImage:
    if mask.dtype != np.uint8:
        mask = mask.astype(np.uint8)
    h, w = mask.shape[:2]
    img = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGRA)
    qimg = QImage(img.data, w, h, img.strides[0], QImage.Format.Format_RGBA8888)
    return qimg.copy()


def get_selected_roi(panel):
    router = getattr(panel, "roi_source_router", None)
    capture = getattr(router, "capture_selected_roi", None)
    if callable(capture):
        snapshot = capture(panel)
        if snapshot is None:
            return None, None
        return snapshot.image, QRectF(*snapshot.rect)
    try:
        setattr(panel, "last_roi_error", {})
    except Exception:
        pass
    subject = panel.mw.canvas_controller.selection_subject
    sid = subject.id if getattr(subject, "kind", None).value == "element" else None
    if not sid:
        return None, None
    elem = panel.mw.selection_manager.get_element_by_id(sid)
    if not elem:
        _set_roi_error(
            panel,
            "selected_element_missing",
            f"Selected element {sid} was not found.",
        )
        return None, None
    if is_geometry_only_selection_area(elem):
        message = (
            "CV ROI cannot be cropped from a geometry-only selection area. "
            "Select an image-backed element or attach a real source image."
        )
        logger.warning("get_selected_roi: %s element_id=%s", message, sid)
        _set_roi_error(panel, "selection_area_geometry_only", message)
        return None, None
    rect = QRect(elem.x1, elem.y1, elem.width, elem.height)
    source_result = require_real_source_image(
        panel,
        operation="get_selected_roi",
        check_selected_area=False,
    )
    if not source_result.ok:
        logger.warning(
            "get_selected_roi: %s element_id=%s",
            source_result.message,
            sid,
        )
        _set_roi_error(panel, source_result.code, source_result.message)
        return None, None
    pix = source_result.pixmap
    crop = pix.copy(rect)
    img = crop.toImage()
    bgr = qimage_to_numpy_bgr(img)
    return bgr, rect


def _set_roi_error(panel, code: str, message: str) -> None:
    try:
        setattr(
            panel,
            "last_roi_error",
            {
                "code": str(code or ""),
                "message": str(message or ""),
                "severity": "error",
            },
        )
    except Exception:
        logger.debug("get_selected_roi: failed to store ROI diagnostic", exc_info=True)
