"""One explicit rectangular region within a live, registered Qt window."""

import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QPainter, QMouseEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from .candidates import alive
from ui_common.highlight_overlay import HighlightOverlay


class _RegionOverlay(HighlightOverlay):
    def __init__(self, parent):
        super().__init__(parent, object_name="feedbackRegionOverlay")
        self.bounds = QRect()
        self.setGeometry(parent.rect())

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            painter.fillRect(QRect(4, 4, max(1, self.width() - 8), 48), self.palette().window())
            painter.drawText(QRect(12, 8, max(1, self.width() - 24), 40),
                             Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap,
                             self.tr("Drag to choose a window region. Escape cancels. Input fields will be masked."))


class RegionPicker(QObject):
    selected = Signal(object, object)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._window = None
        self._overlay = None
        self._origin = None

    @property
    def active(self):
        return self._window is not None

    def start(self, window):
        if self.active or not alive(window) or not window.isVisible():
            return False
        self._window = weakref.ref(window)
        self._origin = None
        self._overlay = _RegionOverlay(window)
        self._overlay.show()
        self._overlay.raise_()
        QApplication.instance().installEventFilter(self)
        return True

    def cancel(self):
        if self.active:
            self._end()
            self.cancelled.emit()

    def _end(self):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        if alive(self._overlay):
            self._overlay.hide()
            self._overlay.deleteLater()
        self._window = self._overlay = self._origin = None

    def eventFilter(self, target, event):
        if not isinstance(event, QEvent) or not isinstance(target, QObject):
            return False
        window = self._window() if self._window is not None else None
        if not alive(window):
            self.cancel()
            return False
        kind = event.type()
        if kind == QEvent.Type.ApplicationDeactivate:
            self.cancel()
            return False
        if target is window and kind in {QEvent.Type.Hide, QEvent.Type.Close, QEvent.Type.Destroy}:
            self.cancel()
            return False
        if not isinstance(target, QWidget) or not (target is window or window.isAncestorOf(target)):
            return False
        if QApplication.activeModalWidget() is not None:
            self.cancel()
            return False
        if kind == QEvent.Type.Resize and target is window:
            # A resize changes the requested coordinate space; ask for a new region.
            self.cancel()
            return False
        if kind == QEvent.Type.InputMethod:
            self.cancel()
            return False
        if isinstance(event, QMouseEvent) and kind in {
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
                QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick}:
            point = window.mapFromGlobal(event.globalPosition().toPoint())
            point = QPoint(max(0, min(point.x(), window.width() - 1)),
                           max(0, min(point.y(), window.height() - 1)))
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._origin = point
            if self._origin is not None:
                bounds = QRect(self._origin, point).normalized().intersected(window.rect())
                self._overlay.bounds = bounds
                global_bounds = bounds.translated(window.mapToGlobal(QPoint()))
                self._overlay.set_highlights(global_bounds, animate=False)
                if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                    self._end()
                    if bounds.width() >= 2 and bounds.height() >= 2:
                        self.selected.emit(window, bounds)
                    else:
                        self.cancelled.emit()
            event.accept()
            return True
        if isinstance(event, QKeyEvent) and kind in {QEvent.Type.KeyPress, QEvent.Type.KeyRelease}:
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.cancel()
            event.accept()
            return True
        if kind in {QEvent.Type.Wheel, QEvent.Type.ContextMenu, QEvent.Type.Shortcut,
                    QEvent.Type.ShortcutOverride, QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate,
                    QEvent.Type.TouchEnd, QEvent.Type.TabletPress, QEvent.Type.TabletMove,
                    QEvent.Type.TabletRelease}:
            event.accept()
            return True
        return False
