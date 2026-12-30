"""The place of the character beside the zoom indicator, and the sign which tells what its agent does.

At this size a pose cannot be read: the head is larger than an arm. The sign carries the state.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from ui_common.agent_sign import draw_sign
from ui_common.literal_text import literal_text

_BESIDE = 20  # from the middle of the figure to the middle of the sign


class CompanionPerch(QWidget):
    """Empty layout space, the sign and the words of the list for the pointer and a screen reader."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("canvasCompanionPerch")
        self.setFixedSize(72, 22)
        self.setMouseTracking(True)
        self.sign = ""

    def _center(self) -> QPointF:
        middle = QRectF(self.rect()).center()
        return QPointF(middle.x() + _BESIDE, middle.y())

    def sign_at(self, point) -> bool:
        """The sign asks for a click as well as the figure does."""
        return self.sign not in ("", "away") and (QPointF(point) - self._center()).manhattanLength() <= 12

    def show_sign(self, sign: str, words: str) -> None:
        if words != self.accessibleDescription():
            self.setAccessibleDescription(words)
            self.setToolTip(literal_text(words))
        if sign != self.sign:
            self.sign = sign
            self.update()

    def paintEvent(self, _event) -> None:
        if self.sign:
            painter = QPainter(self)
            draw_sign(painter, self._center(), self.sign, self.palette())
            painter.end()


__all__ = ["CompanionPerch", "draw_sign"]
