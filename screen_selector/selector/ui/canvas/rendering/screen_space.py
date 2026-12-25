"""Paint Canvas interface decorations in logical screen pixels."""

from contextlib import contextmanager
from collections.abc import Iterator

from PySide6.QtGui import QPainter, QTransform


@contextmanager
def screen_space(painter: QPainter) -> Iterator[QTransform]:
    """Yield the image-to-screen transform while preserving painter and DPR state."""
    transform = QTransform(painter.worldTransform())
    painter.save()
    painter.resetTransform()
    try:
        yield transform
    finally:
        painter.restore()
