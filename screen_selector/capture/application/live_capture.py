"""Device operations belong to the isolated live worker, never the GUI."""
from __future__ import annotations

from screph_capture.live_protocol import LiveFrame, MAX_FRAME_BYTES


class OpenCVLiveDevice:
    def __init__(self):
        import cv2
        self.cv2 = cv2
        self.capture = cv2.VideoCapture()

    def open(self, request):
        from ..domain.external_sources import _resolve_cv2_backend
        backend = _resolve_cv2_backend(self.cv2, request.backend)
        if not self.capture.open(request.target, backend) or not self.capture.isOpened():
            raise RuntimeError("OpenCV could not open the selected live source")

    def read(self):
        import numpy as np
        ok, frame = self.capture.read()
        if not ok or frame is None:
            raise RuntimeError("Live source did not return a frame")
        if frame.dtype != np.uint8 or frame.ndim not in {2, 3}:
            raise ValueError("Live source must return uint8 pixels")
        channels = 1 if frame.ndim == 2 else frame.shape[2]
        if channels not in {1, 3, 4} or frame.nbytes > MAX_FRAME_BYTES:
            raise ValueError("Unsupported live frame shape or byte size")
        # Qt interprets BGR/BGRA on the GUI side. Copy before the next native read.
        return int(frame.shape[1]), int(frame.shape[0]), int(channels), frame.tobytes(order="C")

    def release(self):
        self.capture.release()


def frame_to_pixmap(frame: LiveFrame):
    """Create GUI-only QPixmap from independently owned packed pixel bytes."""
    from PySide6.QtGui import QImage, QPixmap
    from utils.qt_threading import require_qt_gui_thread
    if not require_qt_gui_thread("live capture pixmap"):
        raise RuntimeError("Live pixmap conversion requires the GUI thread")
    formats = {1: QImage.Format_Grayscale8, 3: QImage.Format_BGR888, 4: QImage.Format_ARGB32}
    image = QImage(frame.pixels, frame.width, frame.height,
                   frame.width * frame.channels, formats[frame.channels]).copy()
    if image.isNull():
        raise ValueError("Live frame conversion returned a null image")
    return QPixmap.fromImage(image)
