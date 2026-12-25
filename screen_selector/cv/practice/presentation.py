"""Optional visual aids; never send input or modify the Canvas document."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget
from shiboken6 import isValid

from ui_common.highlight_overlay import HighlightOverlay, visible_widget_global_rect


class TargetHighlight:
    """Resolve afresh while visible, including after language/schema rebuilds."""

    def __init__(self, parent):
        self.timer = QTimer(parent)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.band = None
        self.resolve = None
        self.remaining = 0

    def show(self, resolve, *, reduced_motion=False):
        self.resolve = resolve
        self.remaining = 40
        self.refresh(animate=True, reduced_motion=reduced_motion)
        if self.resolve is not None:
            self.timer.start()

    def refresh(self, *, animate=False, reduced_motion=None):
        self.remaining -= 1
        target = self.resolve() if self.resolve else None
        if self.remaining <= 0 or target is None or not isValid(target) or not target.isVisible():
            self.clear()
            return
        window = target.window()
        if self.band is None or not isValid(self.band) or self.band.parentWidget() is not window:
            if self.band is not None and isValid(self.band):
                self.band.hide()
                self.band.deleteLater()
            self.band = HighlightOverlay(window, object_name="cvPracticeHighlight")
        if reduced_motion is not None:
            self.band.reduced_motion = reduced_motion
        self.band.set_highlights(visible_widget_global_rect(target, window), animate=animate)
        self.band.show()
        self.band.raise_()

    def clear(self):
        self.timer.stop()
        self.resolve = None
        if self.band is not None:
            if isValid(self.band):
                self.band.hide()
                self.band.deleteLater()
            self.band = None


class RectangleGesture(QWidget):
    """A labelled sketch of one drag, visibly separate from the real Canvas."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("cvPracticeGestureSketch")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(1800)
        self.animation.valueChanged.connect(lambda _: self.update())
        self.hide()

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(self.fontMetrics().averageCharWidth() * 30, self.fontMetrics().height() * 5)

    def play(self, *, reduced_motion=False):
        self.show()
        self.animation.stop()
        self.animation.start()
        if reduced_motion:
            self.animation.setCurrentTime(self.animation.duration())

    def pause(self):
        if self.animation.state() == QVariantAnimation.State.Running:
            self.animation.pause()
        elif self.animation.state() == QVariantAnimation.State.Paused:
            self.animation.resume()

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(12, 10, -24, -16)
        start = area.topLeft()
        fraction = float(self.animation.currentValue() or 0.0)
        end = start + QPointF(area.width() * fraction, area.height() * fraction)
        painter.setPen(QPen(self.palette().text().color(), 2, Qt.PenStyle.DashLine))
        painter.drawRect(QRectF(start, end))
        painter.setBrush(self.palette().highlight())
        painter.setPen(QPen(self.palette().text().color(), 1))
        painter.drawEllipse(start, 4, 4)
        painter.drawPolygon(QPolygonF([end, end + QPointF(0, 16), end + QPointF(5, 11),
                                      end + QPointF(11, 11)]))
        painter.end()
