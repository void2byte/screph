"""Bounded, asynchronous preparation of captured and selected Canvas frames."""

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage

from screen_selector.selector.persistence.source_material_identity import (
    image_identity, normalize_source_preview_image,
)
from ui_common.worker_result import WorkerResult


@dataclass(frozen=True)
class PreparedCapturePreview:
    image: QImage
    metadata: dict
    digest: str


def _decoded(source):
    return QImage(str(source)) if isinstance(source, Path) else source


class _Prepare(QRunnable):
    def __init__(self, epoch, image, metadata, deliver):
        super().__init__()
        self.epoch, self.image, self.metadata = epoch, image, metadata
        self.result = WorkerResult(deliver)

    def run(self):
        try:
            image = _decoded(self.image)
            if image.isNull():
                raise OSError(QCoreApplication.translate(
                    "CaptureBridge", "Не удалось прочитать сохранённый кадр",
                ))
            # QPixmap commonly yields RGB32 even for an RGBA source. Publish the
            # same normalized value the durable source decoder produces, and
            # identify exactly those pixels (ADR-050).
            image = normalize_source_preview_image(image)
            result = PreparedCapturePreview(image, self.metadata, image_identity(image))
            error = None
        except Exception as exc:
            result, error = None, exc
        self.result.deliver(self.epoch, result, error)


class CapturePreviewPreparer(QObject):
    """One running preparation and one replaceable pending frame; no widget in workers."""

    ready = Signal(object)
    failed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._epoch = 0
        self._pending = None
        self._running = None
        self._closed = False

    def submit(self, image: QImage | Path, metadata: dict):
        if self._closed:
            return
        # Detach before handing pixels to another thread, including writable buffers.
        self._pending = (image if isinstance(image, Path) else image.copy(), deepcopy(metadata))
        self._start_pending()

    def invalidate(self):
        self._epoch += 1
        self._pending = None

    @Slot()
    def close(self):
        self._closed = True
        self.invalidate()

    def _start_pending(self):
        if self._closed or self._running is not None or self._pending is None:
            return
        image, metadata = self._pending
        self._pending = None
        self._running = job = _Prepare(self._epoch, image, metadata, self._complete)
        QThreadPool.globalInstance().start(job)

    @Slot(object)
    def _complete(self, values):
        epoch, result, error = values
        self._running = None
        if not self._closed and epoch == self._epoch:
            if error is None:
                self.ready.emit(result)
            else:
                self.failed.emit(error)
        self._start_pending()
