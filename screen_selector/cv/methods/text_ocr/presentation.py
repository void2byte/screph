"""Shared word-mask and preview rendering, independent of the OCR engine."""

import cv2
import numpy as np
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QPen, QColor


def render_ocr_words(image, words, lines=()):
    h, w = image.shape[:2]
    if image.ndim == 2:
        rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    else:
        rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB if image.shape[2] == 4 else cv2.COLOR_BGR2RGB)
    preview = QImage(rgb.data, w, h, rgb.strides[0], QImage.Format.Format_RGB888).copy()
    mask = np.zeros((h, w), dtype=np.uint8)
    contours = []
    painter = QPainter(preview)
    painter.setPen(QPen(QColor(0, 255, 0), 2))
    has_gui = isinstance(QGuiApplication.instance(), QGuiApplication)
    try:
        for item in words:
            x, y, bw, bh = item["box"]
            painter.drawRect(x, y, bw, bh)
            if has_gui:
                painter.drawText(x, max(0, y - 5), item["text"])
            cv2.rectangle(mask, (x, y), (x + bw, y + bh), 255, -1)
            contours.append(np.array([[x, y], [x+bw, y], [x+bw, y+bh], [x, y+bh]], dtype=np.int32))
        if not words:
            # Native lines still have geometry even when character alignment is unavailable.
            for item in lines:
                x, y, bw, bh = item["box"]
                painter.drawRect(x, y, bw, bh)
                cv2.rectangle(mask, (x, y), (x + bw, y + bh), 255, -1)
    finally:
        painter.end()
    return mask, contours, preview
