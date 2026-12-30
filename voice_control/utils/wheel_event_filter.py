"""
Global event filter that disables changing values with the mouse wheel.

Solves this problem: when the user scrolls the interface and the cursor lands
on a QSpinBox, QComboBox and the like, the mouse wheel changes the widget
value instead of scrolling the page.

Usage:
    from gui.wheel_event_filter import WheelEventFilter, apply_wheel_filter_to_app

    # Apply to the whole application
    app = QApplication(sys.argv)
    apply_wheel_filter_to_app(app)

    # Or to a single widget
    filter = WheelEventFilter()
    widget.installEventFilter(filter)
    widget.setFocusPolicy(Qt.StrongFocus)
"""

import logging
from PySide6.QtCore import QObject, QEvent, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QApplication, QWidget, QSlider

from ui_common.widget_events import watch_widget_events

logger = logging.getLogger(__name__)

# Widget types for which scrolling is blocked
WHEEL_BLOCKED_WIDGETS = (
    QAbstractSpinBox,  # QSpinBox, QDoubleSpinBox, QDateTimeEdit, etc.
    QComboBox,
    QSlider,
)


class WheelEventFilter(QObject):
    """
    Event filter that blocks changing values with the mouse wheel
    for widgets regardless of focus.

    Works for:
    - QSpinBox, QDoubleSpinBox
    - QComboBox
    - QDateTimeEdit, QTimeEdit, QDateEdit
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._blocked_count = 0

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """
        Filters mouse wheel events.

        Returns:
            True if the event is blocked (must not be handled by the widget)
            False if the event must be handled normally
        """
        if not isinstance(obj, QObject) or not isinstance(event, QEvent):
            return False

        if event.type() == QEvent.Wheel:
            if isinstance(obj, WHEEL_BLOCKED_WIDGETS):
                event.ignore()
                self._blocked_count += 1
                if self._blocked_count % 100 == 1:
                    logger.debug(
                        f"[WheelFilter] Blocked {self._blocked_count} scroll events"
                    )
                return True

        return False

    def get_blocked_count(self) -> int:
        """Returns the number of blocked events (for debugging)."""
        return self._blocked_count


def apply_wheel_filter_to_widget(
    widget: QWidget, filter_instance: WheelEventFilter = None
):
    """
    Applies the mouse wheel filter to a widget and all of its children.

    Args:
        widget: Root widget
        filter_instance: Filter instance (if None, a new one is created)

    Returns:
        Number of widgets the filter was applied to
    """
    if filter_instance is None:
        filter_instance = WheelEventFilter(widget)

    count = 0

    # Find all child widgets of the required types
    for child in widget.findChildren(QWidget):
        if isinstance(child, WHEEL_BLOCKED_WIDGETS):
            child.installEventFilter(filter_instance)
            count += 1

    # Also check the widget itself
    if isinstance(widget, WHEEL_BLOCKED_WIDGETS):
        widget.installEventFilter(filter_instance)
        count += 1

    logger.debug(f"[WheelFilter] Filter applied to {count} widgets")
    return count


def apply_wheel_filter_to_app(app: QApplication):
    """
    Applies a global filter to the whole application.

    The filter is applied automatically to all new widgets.

    Args:
        app: QApplication instance

    Returns:
        The global filter instance
    """
    global_filter = WheelEventFilter(app)
    watch_widget_events(app, global_filter, QEvent.Type.Wheel)

    total_count = 0
    for widget in app.allWidgets():
        if isinstance(widget, WHEEL_BLOCKED_WIDGETS):
            total_count += 1

    logger.info(
        f"[WheelFilter] Global filter installed. Configured {total_count} widgets."
    )
    return global_filter


class WheelBlockingMixin:
    """
    Mixin for widgets that need protection from accidental scrolling.

    Usage:
        class MySpinBox(WheelBlockingMixin, QSpinBox):
            pass
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def wheelEvent(self, event):
        event.ignore()
