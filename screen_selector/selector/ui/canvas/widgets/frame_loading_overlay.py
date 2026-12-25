"""Transient cover for a Canvas whose selected frame is still being loaded."""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


class CanvasFrameLoadingOverlay(QWidget):
    """Block stale Canvas interaction while showing frame loading or failure."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("canvasFrameLoadingOverlay")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._frame_index: int | None = None
        self._error: str | None = None
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(85)
        self._timer.timeout.connect(self._advance_spinner)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.hide()

    def set_loading_frame(self, frame_index: int | None) -> None:
        """Display a zero-based frame number, or remove the cover with ``None``."""
        if frame_index is None:
            self._frame_index = None
            self._error = None
            self._sync_presentation()
            self.hide()
            return
        self._frame_index = int(frame_index)
        self._error = None
        self._phase = 0
        self._sync_presentation()
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self._sync_timer()

    def set_error(self, frame_index: int, message: str) -> None:
        """Keep a failed frame covered and marked, without running the spinner."""
        self._frame_index = int(frame_index)
        self._error = str(message)
        self._sync_presentation()
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self._sync_timer()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def event(self, event) -> bool:
        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.MouseMove,
            QEvent.Type.Wheel,
            QEvent.Type.ContextMenu,
        ):
            event.accept()
            return True
        return super().event(event)

    def changeEvent(self, event) -> None:
        if event.type() in (QEvent.Type.LanguageChange, QEvent.Type.PaletteChange):
            self._sync_presentation()
        super().changeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)

    def _sync_timer(self) -> None:
        if self.isVisible() and self._frame_index is not None and self._error is None:
            self._timer.start()
        else:
            self._timer.stop()

    def _advance_spinner(self) -> None:
        self._phase = (self._phase + 1) % 12
        self.update()

    def _status_text(self) -> str:
        if self._frame_index is None:
            return ""
        frame = self._frame_index + 1
        if self._error is not None:
            return self.tr("Не удалось загрузить кадр {frame}: {message}").format(
                frame=frame, message=self._error
            )
        return self.tr("Загрузка кадра {frame}…").format(frame=frame)

    def _sync_presentation(self) -> None:
        self.setAccessibleName(self._status_text())
        self.update()

    def paintEvent(self, event) -> None:
        if self._frame_index is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        shade = QColor(palette.color(palette.ColorRole.Shadow))
        shade.setAlpha(68)
        painter.fillRect(event.rect(), shade)

        text = self._status_text()
        font_metrics = painter.fontMetrics()
        panel_width = min(max(font_metrics.horizontalAdvance(text) + 72, 180), max(self.width() - 24, 1))
        panel_height = 48
        panel = QRectF(
            (self.width() - panel_width) / 2,
            (self.height() - panel_height) / 2,
            panel_width,
            panel_height,
        )
        background = QColor(palette.color(palette.ColorRole.Window))
        background.setAlpha(235)
        painter.setPen(QPen(palette.color(palette.ColorRole.Mid)))
        painter.setBrush(background)
        painter.drawRoundedRect(panel, 9, 9)

        icon_x = panel.left() + 26
        icon_y = panel.center().y()
        if self._error is None:
            accent = palette.color(palette.ColorRole.Highlight)
            for step in range(12):
                angle = 2 * math.pi * step / 12
                dot = QColor(accent)
                dot.setAlpha(55 + 200 * ((step - self._phase) % 12) // 11)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(dot)
                painter.drawEllipse(
                    QRectF(icon_x + 10 * math.sin(angle) - 2,
                           icon_y - 10 * math.cos(angle) - 2, 4, 4)
                )
        else:
            painter.setPen(QPen(palette.color(palette.ColorRole.WindowText), 2))
            painter.drawLine(int(icon_x), int(icon_y - 8), int(icon_x), int(icon_y + 3))
            painter.drawPoint(int(icon_x), int(icon_y + 8))

        painter.setPen(palette.color(palette.ColorRole.WindowText))
        text_rect = panel.adjusted(51, 0, -12, 0)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            font_metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(int(text_rect.width()), 0)),
        )
        painter.end()


__all__ = ["CanvasFrameLoadingOverlay"]
