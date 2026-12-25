"""Image decoding and encoding for the support chat, outside the GUI thread."""

from __future__ import annotations

from pathlib import Path
from typing import Callable
from uuid import uuid4

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRunnable, QSize, Qt, QThreadPool
from PySide6.QtGui import QImage, QImageReader

from ui_common.worker_result import WorkerResult

RASTER_FORMATS = frozenset({b"png", b"jpeg", b"jpg", b"gif", b"webp", b"bmp"})


def _read(source: bytes | str, bound: QSize | None) -> QImage | None:
    buffer = None
    if isinstance(source, str):
        reader = QImageReader(source)
    else:
        data = QByteArray(source)
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    # The bytes choose the decoder, so vector and exotic plugins stay unreachable.
    reader.setDecideFormatFromContent(True)
    if bytes(reader.format()).lower() not in RASTER_FORMATS:
        return None
    image = reader.read()
    if image.isNull():
        return None
    if bound is not None and (image.width() > bound.width() or image.height() > bound.height()):
        image = image.scaled(bound, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image


class _Job(QRunnable):
    def __init__(self, work: Callable[[], object], slot: Callable[[object], None]):
        super().__init__()
        self._work = work
        self._result = WorkerResult(lambda values: slot(values[0]))

    def run(self) -> None:
        try:
            outcome = self._work()
        except Exception:
            outcome = None
        self._result.deliver(outcome)


def decode_image(source: bytes | str, slot: Callable[[object], None], *, bound: QSize | None = None) -> None:
    """Deliver a QImage, or None when the source is not a supported raster image."""
    QThreadPool.globalInstance().start(_Job(lambda: _read(source, bound), slot))


def pasted_image_path(folder: Path) -> Path:
    return folder / f"pasted-{uuid4().hex}.png"


def save_pasted_image(image: QImage, folder: Path, slot: Callable[[object], None]) -> None:
    """Deliver the path of the written PNG, or None when it cannot be written."""
    image = QImage(image)

    def work() -> str | None:
        folder.mkdir(parents=True, exist_ok=True)
        path = pasted_image_path(folder)
        return str(path) if image.save(str(path), "PNG") else None

    QThreadPool.globalInstance().start(_Job(work, slot))


def discard_pasted_image(path: str, folder: Path) -> None:
    """Delete only a file that this module created in its own folder."""
    if not path:
        return
    target = Path(path)
    if target.parent == folder and target.name.startswith("pasted-") and target.suffix == ".png":
        try:
            target.unlink(missing_ok=True)
        except OSError:
            # The file stays as an ordinary local leftover; the draft no longer refers to it.
            pass
