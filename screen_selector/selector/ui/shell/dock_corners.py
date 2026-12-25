"""The side panels reach the bottom of the window; the lower and the upper panel lie between them.

The panels at the sides are tall and narrow: tools, properties and the chat need height. A panel without
neighbours at its side takes the whole width by itself, so the rule does not depend on what is open.

Qt stores corner ownership inside ``saveState``; call :func:`apply` after every ``restoreState`` so that an
older saved layout follows the same rule.
"""

from PySide6.QtCore import Qt

_OWNERS = (
    (Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea),
    (Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea),
    (Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea),
    (Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea),
)


def apply(main_window) -> None:
    for corner, side in _OWNERS:
        main_window.setCorner(corner, side)
