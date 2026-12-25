"""Compact, accessible labels for the support chat header."""

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QLabel, QSizePolicy

from ui_common.literal_text import literal_text


class ElidedHeaderLabel(QLabel):
    """Keep the semantic text while painting only what fits on one line."""

    def __init__(self, *, preferred_chars: int, minimum_chars: int, parent=None):
        super().__init__(parent)
        self._full_text = ""
        self._preferred_chars = preferred_chars
        self._minimum_chars = minimum_chars
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def setText(self, text):
        self._full_text = str(text)
        self.setToolTip(literal_text(self._full_text))
        self.setAccessibleName(self._full_text)
        self._sync_elision()

    def text(self):
        return self._full_text

    def sizeHint(self):
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        width = min(
            metrics.horizontalAdvance(self._full_text) + 2,
            metrics.horizontalAdvance("M" * self._preferred_chars),
        )
        return QSize(width, hint.height())

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        width = self.fontMetrics().horizontalAdvance("M" * self._minimum_chars)
        return QSize(width, hint.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_elision()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._sync_elision()
            self.updateGeometry()

    def _sync_elision(self):
        available = max(0, self.contentsRect().width())
        visible = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, available,
        )
        QLabel.setText(self, visible)
