"""Lightweight overlay for latency-sensitive canvas interaction visuals."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget


class CanvasInteractionOverlay(QWidget):
    """Paint pointer guides and transient frames outside the full scene."""

    def __init__(self, canvas_view: QWidget) -> None:
        super().__init__(canvas_view)
        self._canvas_view = canvas_view
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setGeometry(canvas_view.rect())
        self.show()

    def sync_geometry(self) -> None:
        self.setGeometry(self._canvas_view.rect())
        self.raise_()

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            self._canvas_view._draw_interaction_overlay(painter)
        finally:
            painter.end()


__all__ = ["CanvasInteractionOverlay"]
