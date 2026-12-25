"""Thumbnail grid that explains its empty state instead of showing a blank area."""

from __future__ import annotations

from PySide6.QtCore import Property, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QListView


class SampleGridView(QListView):
    """``QListView`` with a centred placeholder while the model has no rows."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._placeholder_text = ""

    def placeholder_text(self) -> str:
        return self._placeholder_text

    def set_placeholder_text(self, text: str) -> None:
        self._placeholder_text = str(text or "")
        self.viewport().update()

    # Exposed as a Qt property so Learning's static translation bindings apply.
    placeholderText = Property(str, placeholder_text, set_placeholder_text)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        model = self.model()
        if not self._placeholder_text or (
            model is not None and model.rowCount(self.rootIndex()) > 0
        ):
            return
        painter = QPainter(self.viewport())
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(
            self.viewport().rect().adjusted(12, 12, -12, -12),
            int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
            self._placeholder_text,
        )
        painter.end()
