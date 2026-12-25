"""One transient, per-source processing rectangle in the primary Canvas.

Only the trial owner receives committed geometry. Canvas annotations, active
subject, tool selection and their history are never changed by this adapter.
"""
from math import isfinite

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QWidget


def integer_rect(values):
    x, y, width, height = map(float, values)
    if not all(isfinite(value) for value in (x, y, width, height)):
        raise ValueError("The trial rectangle must have finite coordinates.")
    left, right = sorted((round(x), round(x + width)))
    top, bottom = sorted((round(y), round(y + height)))
    return (left, top, max(1, right - left), max(1, bottom - top))


class _RoiOverlay(QWidget):
    def __init__(self, adapter, view):
        super().__init__(view)
        self.adapter = adapter
        self.setObjectName("CVPinnedProcessingRoi")
        self.setAccessibleName(self.tr("Рамка пробной обработки"))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(view.rect())

    def paintEvent(self, _event):
        adapter = self.adapter
        if not adapter.active or adapter.current_rect is None:
            return
        rect = adapter._widget_rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        color = palette.highlight().color()
        fill = palette.highlight().color()
        fill.setAlpha(24)
        painter.setPen(QPen(color, 2, Qt.PenStyle.DashLine))
        painter.setBrush(fill)
        painter.drawRect(rect)
        painter.setBrush(palette.base())
        painter.setPen(QPen(color, 1.5))
        if not adapter._full_image():
            for point in adapter._handles(rect).values():
                painter.drawRect(QRectF(point.x() - 4, point.y() - 4, 8, 8))
        painter.end()


class TrialCanvasRoi(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.active = False
        self.view = None
        self.overlay = None
        self.current_rect = None
        self._key = ""
        self._gesture = None
        self._cursor_owned = False
        self._ready = False
        checkbox = getattr(owner.panel, "apply_to_full_image_chk", None)
        if checkbox is not None:
            checkbox.toggled.connect(self._full_image_changed)

    def activate(self, initial_rect):
        if self.active:
            return
        controller = getattr(self.owner.panel.mw, "canvas_controller", None)
        view = getattr(controller, "primary_view", None)
        if view is None:
            view = getattr(controller, "canvas_view", None)
        if not isinstance(view, QWidget):
            return
        self.current_rect = integer_rect(initial_rect)
        self.view = view
        self.overlay = _RoiOverlay(self, view)
        self.active = True
        self._ready = True
        self._key = ""
        view.installEventFilter(self)
        view.view_state_changed.connect(self._view_changed)
        self.overlay.show()
        self.overlay.raise_()

    def source_changed(self, source_key):
        if not self.active:
            return
        if source_key == self._key and self._gesture is not None:
            return
        self._gesture = None
        self._restore_cursor()
        self._key = source_key
        session = self.owner.pin_session
        self.current_rect = integer_rect(session.rects.get(source_key, session.default_rect))
        self._ready = True
        self.overlay.show()
        self.overlay.raise_()
        self.overlay.update()

    def pause_for_source(self):
        """Stop gestures immediately while the input owner resolves a new image."""
        if self.active:
            self._gesture = None
            self._ready = False
            self._restore_cursor()
            self.overlay.hide()

    def _view_changed(self, _state):
        if self.active and self._ready:
            self.overlay.setGeometry(self.view.rect())
            self.overlay.update()

    def deactivate(self):
        if not self.active:
            return
        self._gesture = None
        self._restore_cursor()
        self.view.removeEventFilter(self)
        self.view.view_state_changed.disconnect(self._view_changed)
        self.active = False
        self.overlay.hide()
        self.overlay.deleteLater()
        self.overlay = None
        self.view = None

    def _restore_cursor(self):
        if self._cursor_owned:
            if self.view._input_cursor_override == self._owned_cursor_shape:
                self.view.set_input_cursor_override(self._previous_cursor_override)
            self._cursor_owned = False

    def _source_point(self, point):
        return self.view.map_widget_to_canvas(QPointF(point))

    def _full_image(self):
        checkbox = getattr(self.owner.panel, "apply_to_full_image_chk", None)
        return checkbox is not None and checkbox.isChecked()

    def _full_image_changed(self, _checked):
        if self.active:
            self._gesture = None
            self._restore_cursor()
            self.overlay.update()

    def _widget_rect(self):
        x, y, width, height = self.current_rect
        if self._full_image():
            image = self.view.canonical_image()
            if image is not None and not image.isNull():
                x, y, width, height = 0, 0, image.width(), image.height()
        first = self.view.map_canvas_to_widget(QPointF(x, y))
        last = self.view.map_canvas_to_widget(QPointF(x + width, y + height))
        return QRectF(first, last).normalized()

    @staticmethod
    def _handles(rect):
        return {"nw": rect.topLeft(), "n": QPointF(rect.center().x(), rect.top()),
                "ne": rect.topRight(), "e": QPointF(rect.right(), rect.center().y()),
                "se": rect.bottomRight(), "s": QPointF(rect.center().x(), rect.bottom()),
                "sw": rect.bottomLeft(), "w": QPointF(rect.left(), rect.center().y())}

    def _hit(self, position):
        if self._full_image():
            return None
        rect = self._widget_rect()
        for key, point in self._handles(rect).items():
            if abs(position.x() - point.x()) <= 7 and abs(position.y() - point.y()) <= 7:
                return key
        return "move" if rect.contains(position) else None

    def _drag_rect(self, position):
        mode, start, initial = self._gesture
        point = self._source_point(position)
        dx, dy = point.x() - start.x(), point.y() - start.y()
        x, y, width, height = initial
        if mode == "move":
            return integer_rect((x + dx, y + dy, width, height))
        if mode == "draw":
            return integer_rect((start.x(), start.y(), dx, dy))
        left, top, right, bottom = x, y, x + width, y + height
        if "w" in mode:
            left += dx
        if "e" in mode:
            right += dx
        if "n" in mode:
            top += dy
        if "s" in mode:
            bottom += dy
        return integer_rect((left, top, right - left, bottom - top))

    def eventFilter(self, watched, event):
        if not self.active or not self._ready or watched is not self.view:
            return False
        kind = event.type()
        canvas = self.owner.panel.mw.canvas_controller
        get_mode = getattr(canvas, "get_mode", None)
        mode = get_mode() if callable(get_mode) else None
        if str(getattr(mode, "value", "")).startswith("create"):
            # A normal creation tool owns its gesture, even inside the trial ROI.
            # Selection publication will deactivate the old trial before CV sync.
            self._gesture = None
            self._restore_cursor()
            return False
        if kind == QEvent.Type.Resize:
            self.overlay.setGeometry(self.view.rect())
            self.overlay.raise_()
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if self._full_image():
                return False
            hit = self._hit(event.position())
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                hit = "draw"
            if hit is not None:
                self._gesture = (hit, self._source_point(event.position()), self.current_rect)
                self.view.setFocus(Qt.FocusReason.MouseFocusReason)
                return True
        elif kind == QEvent.Type.MouseMove:
            if self._gesture is not None:
                self.current_rect = self._drag_rect(event.position())
                self.overlay.update()
                return True
            hit = self._hit(event.position())
            cursors = {"move": Qt.CursorShape.SizeAllCursor,
                       "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
                       "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor,
                       "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
                       "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor}
            if hit is not None:
                if not self._cursor_owned:
                    self._previous_cursor_override = self.view._input_cursor_override
                self._owned_cursor_shape = cursors[hit]
                self.view.set_input_cursor_override(self._owned_cursor_shape)
                self._cursor_owned = True
                return True
            self._restore_cursor()
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self._gesture is not None:
                initial = self._gesture[2]
                self.current_rect = self._drag_rect(event.position())
                self._gesture = None
                self.overlay.update()
                if self.current_rect != initial:
                    self.owner.roi_changed(self.current_rect)
                return True
        elif kind == QEvent.Type.MouseButtonDblClick and self._hit(event.position()) is not None:
            return True
        elif kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and self._gesture is not None:
            self.current_rect = self._gesture[2]
            self._gesture = None
            self.overlay.update()
            return True
        elif kind in {QEvent.Type.Leave, QEvent.Type.FocusOut}:
            if kind == QEvent.Type.FocusOut and self._gesture is not None:
                self.current_rect = self._gesture[2]
                self._gesture = None
                self.overlay.update()
            self._restore_cursor()
        return False
