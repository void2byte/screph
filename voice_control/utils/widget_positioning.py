from PySide6.QtCore import QObject, QPoint, QTimer, QEvent
from PySide6.QtGui import QGuiApplication


class WidgetPositioningHelper(QObject):
    """Helper for positioning a widget and keeping it within the parent window.

    Features:
    - Placing the widget next to the cursor, respecting window/screen boundaries
    - Automatic position correction when the parent is resized or moved
    - Automatic position correction when the widget itself is resized
    """

    def __init__(self, widget, parent=None, offset: QPoint = QPoint(12, 12)):
        super().__init__(widget)
        self.widget = widget
        self.parent = parent or widget.parentWidget()
        self.offset = offset
        # Listen to events of the parent and of the widget itself
        if self.parent:
            self.parent.installEventFilter(self)
        self.widget.installEventFilter(self)

    @classmethod
    def install(cls, widget, parent=None, offset: QPoint = QPoint(12, 12)):
        """Installs the helper on the given widget and returns the helper instance."""
        return cls(widget=widget, parent=parent, offset=offset)

    def set_parent(self, parent) -> None:
        """Reassign the window inside which the widget is kept."""
        if self.parent is parent:
            return
        if self.parent:
            self.parent.removeEventFilter(self)
        self.parent = parent
        if parent:
            parent.installEventFilter(self)

    def eventFilter(self, obj, event):
        try:
            if (
                obj is self.parent
                and event
                and event.type() in (QEvent.Resize, QEvent.Move)
            ):
                QTimer.singleShot(0, self.clamp_to_parent)
            elif obj is self.widget and event and event.type() == QEvent.Resize:
                QTimer.singleShot(0, self.clamp_to_parent)
        except Exception:
            pass
        return False

    def clamp_to_parent(self):
        """Moves the widget so that it is entirely inside the parent window."""
        try:
            parent = self.parent or self.widget.parentWidget()
            if not parent:
                return
            x, y = self.widget.x(), self.widget.y()
            pw, ph = parent.width(), parent.height()
            ww, wh = self.widget.width(), self.widget.height()
            max_x = max(0, pw - ww)
            max_y = max(0, ph - wh)
            nx = min(max(0, x), max_x)
            ny = min(max(0, y), max_y)
            if nx != x or ny != y:
                self.widget.move(nx, ny)
        except Exception:
            pass

    @staticmethod
    def compute_safe_local_pos(
        global_pos, widget, parent=None, offset: QPoint = QPoint(12, 12)
    ):
        """Computes a safe local position (in parent coordinates) so that
        the widget appears next to the cursor and does not go beyond the window.
        If there is no parent, clamps to the screen (global coordinates).
        """
        try:
            size = widget.sizeHint() if widget.sizeHint().isValid() else widget.size()
            if parent:
                lp = parent.mapFromGlobal(global_pos)
                lx = int(lp.x() + offset.x())
                ly = int(lp.y() + offset.y())
                max_x = max(0, parent.width() - size.width())
                max_y = max(0, parent.height() - size.height())
                if lx > max_x:
                    lx = max_x
                if ly > max_y:
                    ly = max_y
                if lx < 0:
                    lx = 0
                if ly < 0:
                    ly = 0
                return QPoint(lx, ly)
            # Fallback: global coordinates clamped to the screen
            screen = (
                QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
            )
            srect = screen.availableGeometry() if screen else None
            gx = int(global_pos.x() + offset.x())
            gy = int(global_pos.y() + offset.y())
            if srect:
                if gx + size.width() > srect.right():
                    gx = srect.right() - size.width()
                if gy + size.height() > srect.bottom():
                    gy = srect.bottom() - size.height()
                if gx < srect.left():
                    gx = srect.left()
                if gy < srect.top():
                    gy = srect.top()
            return QPoint(gx, gy)
        except Exception:
            # On error, return the original position, converted to parent coordinates if there is a parent
            try:
                return parent.mapFromGlobal(global_pos) if parent else global_pos
            except Exception:
                return global_pos

    @staticmethod
    def compute_smart_local_pos(
        global_pos, widget, parent=None, offset: QPoint = QPoint(12, 12)
    ):
        """Smart choice of the side to appear on relative to the cursor: right/left/below/above.
        Chooses the side with more available space inside the parent. Returns local coordinates.
        """
        try:
            size = widget.sizeHint() if widget.sizeHint().isValid() else widget.size()
            if parent is None:
                # Fall back to the ordinary clamp to the screen
                return WidgetPositioningHelper.compute_safe_local_pos(
                    global_pos, widget, parent, offset
                )
            lp = parent.mapFromGlobal(global_pos)
            pw, ph = parent.width(), parent.height()
            ww, wh = max(1, size.width()), max(1, size.height())
            # Available areas
            space_right = pw - lp.x() - ww
            space_left = lp.x() - ww
            space_bottom = ph - lp.y() - wh
            space_top = lp.y() - wh
            candidates = [
                (space_right, QPoint(lp.x() + offset.x(), lp.y() + offset.y())),
                (
                    space_left,
                    QPoint(max(0, lp.x() - ww - offset.x()), lp.y() + offset.y()),
                ),
                (space_bottom, QPoint(lp.x() + offset.x(), lp.y() + offset.y())),
                (
                    space_top,
                    QPoint(lp.x() + offset.x(), max(0, lp.y() - wh - offset.y())),
                ),
            ]
            # Choose the largest available space
            candidates.sort(key=lambda x: x[0], reverse=True)
            pos = candidates[0][1]
            # Final clamp inside the parent
            max_x = max(0, pw - ww)
            max_y = max(0, ph - wh)
            pos.setX(min(max(0, pos.x()), max_x))
            pos.setY(min(max(0, pos.y()), max_y))
            return pos
        except Exception:
            return WidgetPositioningHelper.compute_safe_local_pos(
                global_pos, widget, parent, offset
            )

    @staticmethod
    def place_near_rect(rect, widget, parent=None, offset: QPoint = QPoint(12, 12)):
        """Computes a local position next to a rectangle (for example, element bounds).
        Places the widget at the bottom-right corner of rect, clamped inside the parent.
        """
        try:
            if parent is None:
                # For simplicity, use the bottom-right corner as the global position
                global_pos = rect.bottomRight()
                return WidgetPositioningHelper.compute_safe_local_pos(
                    global_pos, widget, parent, offset
                )
            # In the parent's local coordinates
            lx = int(rect.right() + offset.x())
            ly = int(rect.bottom() + offset.y())
            size = widget.sizeHint() if widget.sizeHint().isValid() else widget.size()
            ww, wh = max(1, size.width()), max(1, size.height())
            pw, ph = parent.width(), parent.height()
            max_x = max(0, pw - ww)
            max_y = max(0, ph - wh)
            lx = min(max(0, lx), max_x)
            ly = min(max(0, ly), max_y)
            return QPoint(lx, ly)
        except Exception:
            try:
                # If rect is global
                global_pos = rect.bottomRight()
                return WidgetPositioningHelper.compute_safe_local_pos(
                    global_pos, widget, parent, offset
                )
            except Exception:
                return QPoint(0, 0)
