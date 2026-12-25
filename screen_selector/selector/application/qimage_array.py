"""Read-only NumPy access and owned QImage creation helpers."""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage


def qimage_rgba_view(image: QImage) -> np.ndarray:
    if image is None or image.isNull():
        raise ValueError("A non-null QImage is required.")
    if image.format() != QImage.Format.Format_RGBA8888:
        raise ValueError("QImage must use Format_RGBA8888.")
    height = int(image.height())
    width = int(image.width())
    bytes_per_line = int(image.bytesPerLine())
    buffer = np.frombuffer(
        image.constBits(),
        dtype=np.uint8,
        count=int(image.sizeInBytes()),
    )
    rows = buffer.reshape(height, bytes_per_line)
    return rows[:, : width * 4].reshape(height, width, 4)


def rgba_array_to_qimage(array: np.ndarray) -> QImage:
    rgba = np.ascontiguousarray(array, dtype=np.uint8)
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError(
            "RGBA image array must have shape (height, width, 4)."
        )
    height, width, _channels = rgba.shape
    image = QImage(
        rgba.data,
        int(width),
        int(height),
        int(rgba.strides[0]),
        QImage.Format.Format_RGBA8888,
    )
    return image.copy()
