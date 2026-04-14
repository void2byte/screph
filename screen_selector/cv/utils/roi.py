from PySide6.QtGui import QImage
import numpy as np
import cv2


def qimage_to_numpy_bgr(qimg: QImage) -> np.ndarray:
    """
    Конвертирует QImage в numpy array BGR.

    Args:
        qimg: QImage для конвертации

    Returns:
        numpy array в формате BGR

    Raises:
        ValueError: если изображение пустое или null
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
    sid = panel.mw.selection_manager.selected_element_id
    if not sid:
        return None, None
    elem = panel.mw.selection_manager.get_element_by_id(sid)
    if not elem:
        return None, None
    rect = elem.rect
    pix = panel.mw.canvas_view.base_pixmap
    if not pix or pix.isNull():
        return None, None
    crop = pix.copy(rect)
    img = crop.toImage()
    bgr = qimage_to_numpy_bgr(img)
    return bgr, rect
