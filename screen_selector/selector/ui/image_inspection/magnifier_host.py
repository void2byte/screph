"""Host and floating window for detached magnifier mode."""

from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QLayout, QVBoxLayout, QWidget

from screen_selector.selector.ui.image_inspection.magnifier_view import MagnifierView


class MagnifierFloatingWindow(QWidget):
    """Floating borderless window that holds the magnifier view."""
    closed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorMagnifierFloatingWindow")

        # This is an owned tool window, not a global top-most overlay.  Keeping
        # it transient for the selector makes dialogs and other applications
        # stack above it while it can still float over its canvas owner.
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)  # Space for 1px border
        self.setLayout(layout)

        self.resize(252, 252)
        self._drag_position = None
        self._follow_cursor = False

    def set_follow_cursor(self, follow: bool) -> None:
        self._follow_cursor = bool(follow)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self._follow_cursor)

    def mousePressEvent(self, event) -> None:
        if not self._follow_cursor and event.button() == Qt.MouseButton.LeftButton:
            self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not self._follow_cursor and event.buttons() == Qt.MouseButton.LeftButton and self._drag_position is not None:
            self.move(event.globalPosition().toPoint() - self._drag_position)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_position = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        # Draw a thin premium border around the frameless window
        with QPainter(self) as painter:
            pen = QPen(QColor(100, 100, 100), 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawRect(0, 0, self.width() - 1, self.height() - 1)

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)


class MagnifierHost(QObject):
    """Coordinates the MagnifierView placement (embedded vs detached)."""
    detached_changed = Signal(bool)

    def __init__(
        self,
        magnifier_view: MagnifierView,
        embedded_layout: QLayout,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._view = magnifier_view
        self._embedded_layout = embedded_layout
        self._embedded_widget = embedded_layout.parentWidget()
        self._floating_window: MagnifierFloatingWindow | None = None
        self._detached = False
        self._follow_cursor = False
        self._visible = False

    @property
    def is_detached(self) -> bool:
        return self._detached

    @property
    def is_follow_cursor(self) -> bool:
        return self._follow_cursor

    def set_detached(self, detached: bool) -> None:
        detached = bool(detached)
        if self._detached == detached:
            return

        self._detached = detached
        if detached:
            # Remove from embedded layout
            self._embedded_layout.removeWidget(self._view)

            # Create floating window
            owner = (
                self._embedded_widget.window()
                if self._embedded_widget is not None
                else None
            )
            self._floating_window = MagnifierFloatingWindow(owner)
            self._floating_window.set_follow_cursor(self._follow_cursor)
            self._floating_window.layout().addWidget(self._view)
            self._floating_window.closed.connect(self._on_window_closed)
            if self._embedded_widget is not None:
                self._embedded_widget.hide()
            if self._visible:
                self._floating_window.show()
                self._view.show()
        else:
            # Remove from floating window
            if self._floating_window:
                self._floating_window.closed.disconnect(self._on_window_closed)
                self._floating_window.layout().removeWidget(self._view)
                self._floating_window.close()
                self._floating_window.deleteLater()
                self._floating_window = None

            # Put back in embedded layout
            self._embedded_layout.addWidget(self._view)
            if self._embedded_widget is not None:
                self._embedded_widget.setVisible(self._visible)
            self._view.setVisible(self._visible)

        self.detached_changed.emit(self._detached)

    def set_follow_cursor(self, follow: bool) -> None:
        self._follow_cursor = bool(follow)
        if self._floating_window:
            self._floating_window.set_follow_cursor(self._follow_cursor)

    def update_position(self, cursor_pos: QPoint) -> None:
        """Update floating window position to follow cursor with screen boundaries check."""
        if not self._detached or not self._follow_cursor or not self._floating_window:
            return

        screen = QGuiApplication.screenAt(cursor_pos)
        if not screen:
            screen = QGuiApplication.primaryScreen()
        if not screen:
            return

        from ui_common.cursor_placement import place_near_cursor
        self._floating_window.move(place_near_cursor(
            cursor_pos, self._floating_window.size(), screen.availableGeometry()))

    def set_visible(self, visible: bool) -> None:
        """Control visibility based on current mode."""
        self._visible = bool(visible)
        if self._detached:
            if self._floating_window:
                if self._visible:
                    self._floating_window.show()
                    self._floating_window.raise_()
                    self._view.show()
                else:
                    self._floating_window.hide()
        else:
            if self._embedded_widget is not None:
                self._embedded_widget.setVisible(self._visible)
            self._view.setVisible(self._visible)

    def activate_follow_cursor(self) -> None:
        """Switch to detached floating window that follows the cursor immediately.

        This is the primary magnifier UX: Ctrl+M makes the magnifier appear near the
        cursor as a floating overlay without requiring the user to visit the Image tab.
        """
        if not self._detached:
            self.set_detached(True)
        self.set_follow_cursor(True)
        self.set_visible(True)
        # Position it at the current cursor position immediately
        self.update_position(QCursor.pos())
        if self._floating_window and not self._floating_window.isVisible():
            self._floating_window.show()

    def deactivate(self) -> None:
        """Hide the magnifier (keep state for re-activation)."""
        self.set_visible(False)

    def _on_window_closed(self) -> None:
        """Window closed externally or by user, fallback to embedded."""
        self.set_detached(False)

    def cleanup(self) -> None:
        """Return the view to the panel before the floating window is deleted.

        A final Canvas leave event may still publish a probe during shutdown.
        """
        self._visible = False
        self.set_detached(False)
