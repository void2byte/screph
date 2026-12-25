from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Slot
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QSizePolicy, QStylePainter, QToolTip, QWidget,
)

from ui_common.compact_icons import set_compact_icon

from .header_controls import tool_button


class _StatusMessageLabel(QLabel):
    """One line of feedback that gives way to the controls before it."""

    def sizeHint(self):
        size = super().sizeHint()
        size.setWidth(min(size.width(), self.fontMetrics().horizontalAdvance("M" * 28)))
        return size

    def minimumSizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance("…"), super().minimumSizeHint().height())

    def paintEvent(self, event):
        with QStylePainter(self) as painter:
            painter.drawItemText(
                self.contentsRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.palette(), self.isEnabled(),
                self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                             self.contentsRect().width()),
                QPalette.ColorRole.PlaceholderText,
            )


class TimelineStatusBar(QWidget):
    """Feedback of the timeline. An idle, ready timeline shows nothing here.

    "Ready" on every screen said nothing; the strip names only what the user
    cannot see otherwise: that the timeline is still starting, or the last
    message of an operation. A compact strip has no room for a sentence: it
    shows an information mark, and the message is its tooltip.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("timelineStatus")
        self._implementation = "advanced"
        self._backend_name = "pyqtgraph"
        self._ready = False
        self._compact = False
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self.ready_label = QLabel(self)
        self.ready_label.setObjectName("timelineStatusReady")
        self.message_button = tool_button(self, "timelineStatusIndicator")
        self.message_button.clicked.connect(self._show_message)
        self.message_label = _StatusMessageLabel(self)
        self.message_label.setObjectName("timelineStatusMessage")
        self.message_label.setTextFormat(Qt.TextFormat.PlainText)
        self.message_label.setWordWrap(False)
        self.message_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._layout.addWidget(self.ready_label)
        self._layout.addWidget(self.message_button)
        self._layout.addWidget(self.message_label, 1)
        self.retranslate_ui()

    @Slot(str)
    def set_implementation(self, implementation: str) -> None:
        self._implementation = str(implementation or "legacy")
        self._refresh_tooltip()

    @Slot(str)
    def set_selection_backend(self, backend_name: str) -> None:
        self._backend_name = str(backend_name or "pyqtgraph")
        self._refresh_tooltip()

    def details_text(self) -> str:
        """State and implementation for the second layer: tooltip and diagnostics."""
        state = self.tr("Готов") if self._ready else self.tr("Запуск")
        implementation = (
            self.tr("Расширенный таймлайн")
            if self._implementation == "advanced"
            else self.tr("Базовый таймлайн")
        )
        backend = self.tr("Backend: {backend}").format(backend=self._backend_name)
        return "\n".join(part for part in (
            self.message_label.text(), state, implementation, backend) if part)

    def _refresh_tooltip(self) -> None:
        details = self.details_text()
        if self.toolTip() == details:
            return
        for widget in (self, self.ready_label, self.message_label):
            widget.setToolTip(details)
        set_compact_icon(self.message_button, self.tr("Сообщение таймлайна"), glyph="info",
                         tooltip=details)

    def _refresh_visibility(self) -> None:
        has_message = bool(self.message_label.text())
        self.ready_label.setVisible(not self._ready)
        self.message_label.setVisible(has_message and not self._compact)
        self.message_button.setVisible(has_message and self._compact)
        self.setVisible(has_message or not self._ready)

    def _show_message(self) -> None:
        QToolTip.showText(
            self.message_button.mapToGlobal(QPoint(0, self.message_button.height())),
            self.message_button.toolTip(), self.message_button)

    @Slot(bool)
    def set_ready(self, ready: bool) -> None:
        self._ready = bool(ready)
        self.ready_label.setText("" if self._ready else self.tr("Запуск"))
        self._refresh_visibility()
        self._refresh_tooltip()

    @Slot(str)
    def set_status_message(self, message: str) -> None:
        message = str(message or "")
        if message != self.message_label.text():
            self.message_label.setText(message)
            self.message_label.updateGeometry()
        self._refresh_visibility()
        self._refresh_tooltip()

    def set_compact_mode(self, enabled: bool = True) -> None:
        # Feedback stays available in the tooltip without a permanent extra row.
        self._compact = bool(enabled)
        self._refresh_visibility()

    def retranslate_ui(self) -> None:
        self.setToolTip("")
        self.set_ready(self._ready)
