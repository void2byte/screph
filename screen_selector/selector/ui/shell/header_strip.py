"""One header row for the Selector: menus, Canvas status and the mode group.

The menu bar's right corner holds a strip laid out by standard Qt layouts:

* a ``QBoxLayout`` with the Canvas authoring status (short hint, CV
  calculations, simplified workflow, panel switches; stretch 1) and the mode
  row (history, Canvas actions, mode picker, external-agent chip, AI switch,
  help, feedback; natural width, right-aligned);
* the hint is an expanding label with zero minimum width: the layout gives it
  the free room, and it shows nothing when that room is too small to read;
* when even the commands do not fit in one row, the same layout switches to
  two rows (mode row on top, status below) instead of hiding controls.

Each toolbar gets its content width as minimum width, so a layout never hands
it less room than its buttons need and Qt never folds them into the toolbar
overflow. ``QMenuBar`` sizes a corner widget by its ``sizeHint`` only; the
strip therefore reports the menu-bar width left after the menus.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QBoxLayout, QHBoxLayout, QMenuBar, QStyle, QStyleOptionMenuItem, QToolBar, QWidget,
)
from shiboken6 import isValid

# Below this width the hint shows too few words to be useful.
HINT_MIN_WIDTH = 140
_MENU_GAP = 8
_ROW_SPACING = 6
# Menu bar: its width and menu titles. Toolbars: their content (LayoutRequest
# follows a shown/hidden button such as the MCP chip).
_MENU_EVENTS = {QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.StyleChange,
                QEvent.Type.LanguageChange, QEvent.Type.ActionAdded, QEvent.Type.ActionRemoved,
                QEvent.Type.ActionChanged}
_CONTENT_EVENTS = {QEvent.Type.LayoutRequest, QEvent.Type.Show, QEvent.Type.Hide,
                   QEvent.Type.FontChange, QEvent.Type.StyleChange}


def toolbar_frame_extent(toolbar: QToolBar) -> int:
    style = toolbar.style()
    margins = toolbar.contentsMargins()
    return (margins.left() + margins.right()
            + 2 * style.pixelMetric(QStyle.PixelMetric.PM_ToolBarFrameWidth, None, toolbar)
            + 2 * style.pixelMetric(QStyle.PixelMetric.PM_ToolBarItemMargin, None, toolbar))


def menus_width(menu_bar: QMenuBar) -> int:
    """Natural width of the menu titles, independent of the corner widget."""
    style, metrics = menu_bar.style(), menu_bar.fontMetrics()
    spacing = style.pixelMetric(QStyle.PixelMetric.PM_MenuBarItemSpacing, None, menu_bar)
    margin = (style.pixelMetric(QStyle.PixelMetric.PM_MenuBarHMargin, None, menu_bar)
              + style.pixelMetric(QStyle.PixelMetric.PM_MenuBarPanelWidth, None, menu_bar))
    # Measured like QMenuBar measures its items. Never ask the menu bar for its
    # action geometry here: that lays it out, which asks this corner again.
    total = 2 * margin
    for action in menu_bar.actions():
        if not action.isVisible():
            continue
        option = QStyleOptionMenuItem()
        option.initFrom(menu_bar)
        option.menuItemType = QStyleOptionMenuItem.MenuItemType.Normal
        option.text = action.text()
        size = metrics.size(Qt.TextFlag.TextShowMnemonic, action.text())
        size = style.sizeFromContents(QStyle.ContentsType.CT_MenuBarItem, option, size, menu_bar)
        total += size.width() + spacing
    return total


class SelectorHeaderStrip(QWidget):
    """Menu-bar corner widget holding the Canvas status and the mode row."""

    def __init__(self, menu_bar: QMenuBar, status: QToolBar, toolbar: QToolBar):
        super().__init__(menu_bar)
        self.setObjectName("selectorHeaderStrip")
        self._menu_bar = menu_bar
        self.status = status
        self.toolbar = toolbar
        status.setMovable(False)
        status.setFloatable(False)
        self.mode_row = QWidget(self)
        self.mode_row.setObjectName("selectorHeaderModeRow")
        self.mode_layout = QHBoxLayout(self.mode_row)
        self.mode_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_layout.setSpacing(2)
        self.mode_layout.addWidget(toolbar)
        self.rows = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(_ROW_SPACING)
        self.rows.addWidget(status, 1)
        self.rows.addWidget(self.mode_row, 0, Qt.AlignmentFlag.AlignRight)
        self._pending = False
        self._state = None
        for watched in (menu_bar, status, toolbar, self.mode_row):
            watched.installEventFilter(self)
        self.refresh()

    @property
    def wrapped(self) -> bool:
        return self.rows.direction() == QBoxLayout.Direction.BottomToTop

    def available_width(self) -> int:
        return max(0, self._menu_bar.width() - menus_width(self._menu_bar) - _MENU_GAP)

    def eventFilter(self, watched, event):
        events = _MENU_EVENTS if watched is self._menu_bar else _CONTENT_EVENTS
        if event.type() in events and not self._pending:
            self._pending = True
            QTimer.singleShot(0, self, self._refresh_pending)
        return False

    def _refresh_pending(self) -> None:
        self._pending = False
        if isValid(self) and isValid(self._menu_bar):
            self.refresh()

    def refresh(self) -> None:
        # Toolbars fold buttons into their overflow when given less than their
        # content; their content width is therefore their minimum.
        for toolbar, width in ((self.toolbar, self.toolbar.sizeHint().width()),
                               (self.status, self.status.width_without_hint())):
            if toolbar.minimumWidth() != width:
                toolbar.setMinimumWidth(width)
        available = self.available_width()
        one_row = (self.status.minimumWidth() + _ROW_SPACING
                   + self.mode_row.minimumSizeHint().width())
        direction = (QBoxLayout.Direction.LeftToRight if available >= one_row
                     else QBoxLayout.Direction.BottomToTop)
        if self.rows.direction() != direction:
            self.rows.setDirection(direction)
        state = (available, one_row, direction, self.rows.sizeHint().height())
        if state != self._state:
            # Only a real change asks the menu bar (and the window) to re-place us.
            self._state = state
            self.updateGeometry()
            self._menu_bar.updateGeometry()

    def sizeHint(self) -> QSize:
        rows = self.rows.sizeHint()
        width = max(self.available_width(), self.mode_row.minimumSizeHint().width())
        return QSize(width, rows.height())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


def install_header_strip(window) -> SelectorHeaderStrip:
    menu_bar = window.menuBar()
    strip = SelectorHeaderStrip(menu_bar, window.canvas_authoring_status, window.program_mode_toolbar)
    menu_bar.setCornerWidget(strip, Qt.Corner.TopRightCorner)
    strip.show()
    window.header_strip = strip
    # Window-level actions (feedback) join the mode row instead of wrapping the corner.
    window.feedback_header_host = strip.mode_layout
    return strip
