"""Presentation of detached ROS image frames on the GUI thread."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel
import numpy as np


class FramePreview(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("rosFramePreview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(240, 140)
        self._image = None

    def set_frame(self, frame):
        pixels = np.asarray(frame.image)
        if pixels.dtype != np.uint8:
            raise ValueError("ROS preview requires uint8 image pixels")
        if pixels.ndim == 2:
            pixels = np.ascontiguousarray(pixels)
            image_format = QImage.Format.Format_Grayscale8
        elif pixels.ndim == 3 and pixels.shape[2] == 3:
            pixels = np.ascontiguousarray(pixels[:, :, ::-1])
            image_format = QImage.Format.Format_RGB888
        else:
            raise ValueError("ROS preview requires BGR or grayscale pixels")
        self._image = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.strides[0], image_format).copy()
        self._refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh()

    def _refresh(self):
        if self._image is not None:
            self.setPixmap(QPixmap.fromImage(self._image).scaled(
                self.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))
