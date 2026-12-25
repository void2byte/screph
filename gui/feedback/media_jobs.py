"""Value-only image codecs and immutable filesystem operations."""

from dataclasses import dataclass
import json
import math

from PySide6.QtCore import (QBuffer, QByteArray, QCoreApplication, QIODevice, QObject, QRunnable, QSize, Qt,
                            Signal)
from PySide6.QtGui import QColorSpace, QImage, QPainter

from feedback.media_contract import CAPTURE_KIND, MAX_SIDE, PRIVACY_POLICY, USER_IMAGE_KIND, USER_IMAGE_POLICY
from ui_common.context_picker.contracts import Observation, TargetRef


class Result(QObject):
    finished = Signal(int, object)


def png_bytes(image):
    encoded = QByteArray()
    buffer = QBuffer(encoded)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
        raise ValueError("Image encoding failed")
    buffer.close()
    return bytes(encoded)


def opaque_png(image, max_pixels, max_bytes):
    """Only the visible pixels of the image on white, reduced until they fit.

    A new picture is painted instead of cleaning the original, so no text, profile,
    comment or hidden transparent area of the original can remain in the result.
    """
    source = QImage(image)
    source.setDevicePixelRatio(1)
    if source.colorSpace().isValid():
        source = source.convertedToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
    width, height = source.width(), source.height()
    if min(width, height, max_pixels, max_bytes) < 1:
        raise ValueError("Empty image or no space for it")
    factor = min(1, MAX_SIDE / max(width, height), math.sqrt(max_pixels / (width * height)))
    for _ in range(12):
        size = QSize(max(1, int(width * factor)), max(1, int(height * factor)))
        canvas = QImage(size, QImage.Format.Format_RGB888)
        canvas.fill(Qt.GlobalColor.white)
        painter = QPainter()
        if not painter.begin(canvas):
            raise ValueError("Image is too large to copy")
        try:
            painter.drawImage(0, 0, source if size == source.size() else source.scaled(
                size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
        finally:
            painter.end()
        data = png_bytes(canvas)
        if len(data) <= max_bytes:
            return data
        factor *= min(0.9, math.sqrt(max_bytes / len(data)))
    raise ValueError("Image cannot be reduced enough")


class EncodeImage(QRunnable):
    def __init__(self, generation, capture, image, mask_count, parent):
        super().__init__()
        self.generation, self.capture, self.image, self.mask_count = generation, capture, image, mask_count
        self.result = Result(parent)

    def run(self):
        outcome = None
        try:
            data = png_bytes(self.image)
            capture = self.capture
            observation = Observation(
                capture.id, TargetRef("visual", capture.surface_id, "region:" + capture.id),
                capture.surface_id, capture.captured_at,
                QCoreApplication.translate("FeedbackImage", "Область окна"), capture.rect,
                json.dumps({"schema": "qt-visual.v1", "capture_kind": CAPTURE_KIND,
                            "privacy_policy": PRIVACY_POLICY,
                            "device_pixel_ratio": capture.device_pixel_ratio, "mask_count": self.mask_count}),
                level="visual",
            )
            outcome = observation, data
        except (ValueError, RuntimeError):
            pass
        self.result.finished.emit(self.generation, outcome)


class DecodeImage(QRunnable):
    def __init__(self, generation, data, parent):
        super().__init__()
        self.generation, self.data = generation, data
        self.result = Result(parent)

    def run(self):
        image = QImage.fromData(self.data, "PNG")
        self.result.finished.emit(self.generation, None if image.isNull() else image)


@dataclass(frozen=True)
class StoreApproved:
    observation: Observation
    data: bytes

    def __call__(self):
        from feedback.media_store import MediaBlobStore

        return self.observation, MediaBlobStore().put_png(self.data, self.observation.id)


@dataclass(frozen=True)
class StoreUserImage:
    image: QImage
    observation_id: str
    max_pixels: int
    max_bytes: int

    def __call__(self):
        from feedback.media_store import MediaBlobStore

        return MediaBlobStore().put_png(
            opaque_png(self.image, self.max_pixels, self.max_bytes), self.observation_id,
            capture_kind=USER_IMAGE_KIND, privacy_policy=USER_IMAGE_POLICY)


@dataclass(frozen=True)
class ReadOrExport:
    descriptor: object = None
    context: object = None
    media: tuple = ()
    path: str | None = None

    def __call__(self):
        if self.path is not None:
            from feedback.export_bundle import export_bundle

            export_bundle(self.context, self.media, self.path)
            return True
        from feedback.media_store import MediaBlobStore

        return MediaBlobStore().read(self.descriptor)
