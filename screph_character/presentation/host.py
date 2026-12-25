"""Opt-in, layout-stable presentation motion for a real QWidget control."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QApplication, QWidget
from shiboken6 import isValid


class PresentationHost(QWidget):
    """Reserve motion margins while the outer layout keeps its normal geometry.

    ``push`` supplies a pixel displacement, not an input event. The owner must
    call ``advance`` with elapsed seconds; this widget creates no timer.
    """

    _DURATION = 1.4

    def __init__(self, control: QWidget, parent=None, margin: int = 12):
        if not isinstance(control, QWidget) or not isValid(control):
            raise ValueError("PresentationHost requires a live QWidget")
        if not isinstance(margin, int) or margin < 0:
            raise ValueError("margin must be a nonnegative integer")
        super().__init__(parent)
        self.control = control
        self._margin = margin
        self._offset = QPointF()
        self._amplitude = QPointF()
        self._elapsed = 0.0
        self._busy = False
        self._closed = False
        self._pressed = False
        self._resting_rect = QRect()
        self._app = QApplication.instance()
        self.setProperty("robotObstacle", False)
        control.setParent(self)
        self.setFocusProxy(control)
        self._sync_constraints()
        control.show()
        self._place_control()
        self._app.installEventFilter(self)

    @property
    def resting_rect(self) -> QRect:
        return QRect(self._resting_rect)

    @property
    def offset(self) -> QPointF:
        return QPointF(self._offset)

    @property
    def busy(self) -> bool:
        return self._busy

    def _padded(self, size: QSize) -> QSize:
        pad = 2 * self._margin
        return QSize(min(16777215, max(0, size.width()) + pad),
                     min(16777215, max(0, size.height()) + pad))

    def _sync_constraints(self):
        if not isValid(self.control):
            return
        self.setSizePolicy(self.control.sizePolicy())
        self.setMinimumSize(self._padded(self.control.minimumSize()))
        self.setMaximumSize(self._padded(self.control.maximumSize()))
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        return self._padded(self.control.sizeHint()) if isValid(self.control) else QSize()

    def minimumSizeHint(self) -> QSize:
        return self._padded(self.control.minimumSizeHint()) if isValid(self.control) else QSize()

    def hasHeightForWidth(self) -> bool:
        return isValid(self.control) and self.control.hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:
        if not self.hasHeightForWidth():
            return -1
        height = self.control.heightForWidth(max(0, width - 2 * self._margin))
        return height + 2 * self._margin if height >= 0 else -1

    def _place_control(self):
        if (not isValid(self) or not isValid(self.control)
                or self.control.parentWidget() is not self):
            return
        available = self.rect().adjusted(self._margin, self._margin,
                                        -self._margin, -self._margin)
        size = QSize(max(0, available.width()), max(0, available.height()))
        size = size.boundedTo(self.control.maximumSize()).expandedTo(self.control.minimumSize())
        self._resting_rect = QRect(QPoint(self._margin, self._margin), size)
        self.control.setGeometry(self._resting_rect.translated(
            round(self._offset.x()), round(self._offset.y())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_control()

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, "control"):
            self._sync_constraints()
            self._place_control()
        return super().event(event)

    def _belongs(self, widget) -> bool:
        return (isinstance(widget, QWidget) and isValid(widget) and isValid(self.control)
                and (widget is self.control or self.control.isAncestorOf(widget)))

    def _interactive(self) -> bool:
        if (not isValid(self) or not isValid(self.control) or self._closed
                or self.control.parentWidget() is not self
                or not self.isVisible() or not self.control.isVisible()
                or not self.control.isEnabled()):
            return True
        if QApplication.activePopupWidget() is not None or self._pressed:
            return True
        if self._belongs(QApplication.focusWidget()):
            return True
        for widget in [self.control, *self.control.findChildren(QWidget)]:
            if widget.underMouse():
                return True
            if isinstance(widget, QAbstractButton) and widget.isDown():
                return True
            if isinstance(widget, QAbstractSlider) and widget.isSliderDown():
                return True
        return False

    def push(self, impulse: QPointF) -> bool:
        if self._interactive():
            self.reset()
            return False
        if not math.isfinite(impulse.x()) or not math.isfinite(impulse.y()):
            return False
        clamp = lambda value: max(-self._margin, min(self._margin, value))
        amplitude = QPointF(clamp(self._offset.x() + impulse.x()),
                            clamp(self._offset.y() + impulse.y()))
        if amplitude.isNull():
            return False
        self._amplitude = amplitude
        self._offset = QPointF(amplitude)
        self._elapsed = 0.0
        self._busy = True
        self._place_control()
        return True

    def advance(self, seconds: float):
        if not self._busy:
            return
        if self._interactive():
            self.reset()
            return
        if not math.isfinite(seconds) or seconds <= 0:
            return
        self._elapsed += seconds
        if self._elapsed >= self._DURATION:
            self.reset()
            return
        t = self._elapsed
        spring = math.exp(-6 * t) * (math.cos(12 * t) + .5 * math.sin(12 * t))
        self._offset = self._amplitude * spring
        self._place_control()

    def reset(self):
        self._busy = False
        self._elapsed = 0.0
        self._offset = QPointF()
        self._amplitude = QPointF()
        self._place_control()

    def eventFilter(self, watched, event):
        kind = event.type()
        if self._belongs(watched):
            if kind == QEvent.Type.MouseButtonPress:
                self._pressed = True
            elif kind == QEvent.Type.MouseButtonRelease:
                self._pressed = False
            if kind in {QEvent.Type.FocusIn, QEvent.Type.MouseButtonPress,
                        QEvent.Type.KeyPress, QEvent.Type.Enter, QEvent.Type.Hide,
                        QEvent.Type.EnabledChange, QEvent.Type.ParentChange}:
                self.reset()
            if watched is self.control and kind == QEvent.Type.LayoutRequest:
                self._sync_constraints()
                self._place_control()
        if kind == QEvent.Type.Show and isinstance(watched, QWidget):
            if watched.windowType() == Qt.WindowType.Popup:
                self.reset()
        return False

    def closeEvent(self, event):
        self.reset()
        self._closed = True
        self._pressed = False
        if self._app is not None and isValid(self._app):
            self._app.removeEventFilter(self)
        self._app = None
        super().closeEvent(event)
