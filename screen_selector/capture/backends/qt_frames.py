"""Qt conversion helpers for owned backend frames."""

from __future__ import annotations

from PySide6.QtGui import QImage, QPixmap

from screph_capture.contracts import CaptureBackendError, FramePacket


def frame_packet_to_pixmap(frame: FramePacket) -> QPixmap:
    """Create a Qt-owned pixmap from an owned BGRA frame."""

    if frame.pixel_format != "bgra8":
        raise CaptureBackendError(
            f"Unsupported capture pixel format: {frame.pixel_format}"
        )

    image = QImage(
        frame.pixels,
        frame.width,
        frame.height,
        frame.stride,
        QImage.Format_ARGB32,
    ).copy()
    if image.isNull():
        raise CaptureBackendError("Qt could not create an image from the capture frame")

    pixmap = QPixmap.fromImage(image)
    if pixmap.isNull():
        raise CaptureBackendError("Qt could not create a pixmap from the capture frame")
    return pixmap
