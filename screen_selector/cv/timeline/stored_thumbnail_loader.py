"""One background decode/resize at a time for captured timeline previews."""
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QRunnable, QSize, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QImage, QImageReader

from ui_common.worker_result import WorkerResult

from .thumbnail_markup import paint_thumbnail_markup


def read_thumbnail(source: QImage | Path, target_size: QSize | None = None,
                   region: QRect | None = None, markup=None) -> QImage:
    """Decode a preview; ``region`` keeps only that part of the full image.

    The region is cut from the full-resolution image before any scaling, so a
    small marked area stays sharp. A region outside the image is ignored.
    ``markup`` is a snapshot of boxes in frame pixels painted over the result
    (see ``thumbnail_markup``); it maps through the same region.
    """
    target = target_size or QSize(192, 108)
    shown = None  # the region actually cut, in pixels of the whole frame
    if isinstance(source, Path):
        reader = QImageReader(str(source))
        size = reader.size()
        full_size = QSize(size)
        if region is not None and size.isValid():
            region = region.intersected(QRect(0, 0, size.width(), size.height()))
            if not region.isEmpty() and region.size() != size:
                reader.setClipRect(region)
                shown, size = region, region.size()
        if size.isValid() and (size.width() > target.width() or size.height() > target.height()):
            reader.setScaledSize(size.scaled(target, Qt.KeepAspectRatio))
        image = reader.read()
        if not full_size.isValid():
            full_size = image.size()  # Read whole and unscaled: no size was known.
    else:
        image = source
        full_size = image.size()
        if region is not None and not image.isNull():
            region = region.intersected(image.rect())
            if not region.isEmpty() and region != image.rect():
                image, shown = image.copy(region), region
    if image.isNull():
        raise OSError(f"Cannot decode captured frame: {source}")
    if image.width() > target.width() or image.height() > target.height():
        image = image.scaled(target, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    else:
        image = image.copy()
    if markup:
        image = paint_thumbnail_markup(image, markup, full_size, shown)
    return image


class _Decode(QRunnable):
    def __init__(self, deliver, key, source, target_size, region=None, markup=None):
        super().__init__()
        self.key, self.source = key, source
        self.target_size = target_size
        self.region = region
        self.markup = markup
        self.result = WorkerResult(deliver)

    def run(self):
        try:
            # The whole-frame call without markup keeps its two-argument shape.
            if self.markup:
                image = read_thumbnail(self.source, self.target_size, self.region, markup=self.markup)
            elif self.region is None:
                image = read_thumbnail(self.source, self.target_size)
            else:
                image = read_thumbnail(self.source, self.target_size, self.region)
            error = None
        except Exception as exc:
            image, error = None, exc
        self.result.deliver(self.key, image, error)


class StoredThumbnailLoader(QObject):
    """The widget owns its bounded queue; this loader owns only the active job."""

    ready = Signal(object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._job = None
        self._closed = False

    @property
    def busy(self):
        return self._job is not None

    def submit(self, key, source, target_size=None, region=None, markup=None):
        if self._closed or self.busy:
            return False
        # The markup snapshot is plain tuples: safe to read on the worker.
        job = _Decode(self._complete, key, source,
                      QSize(target_size) if target_size is not None else None,
                      QRect(region) if region is not None else None,
                      tuple(markup) if markup else None)
        self._job = job
        QThreadPool.globalInstance().start(job)
        return True

    @Slot(object)
    def _complete(self, values):
        key, image, error = values
        self._job = None
        if not self._closed:
            self.ready.emit(key, image, error)

    def close(self):
        self._closed = True
