"""Explicit presentation for the reviewed compact actions.

Owners supply translated action names on each language/state change. Action text
stays available to menus; buttons expose the same meaning through tooltips and
accessibility while retaining their existing signals, shortcuts and check state.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QToolButton

from .icon_motion import register_icon_motion
from .icons import icon_label, themed_icon


def set_compact_icon(
    control: QAbstractButton | QAction,
    label: str,
    *,
    glyph: str,
    tooltip: str | None = None,
) -> None:
    """Apply one reviewed glyph without using visible text as action state.

    Pass the original explanatory tooltip explicitly, when there is one. Reading
    an old tooltip here would retain stale state or language on repeated updates.
    """
    label = icon_label(label).strip()
    description = (tooltip or label).strip()
    if label and label.casefold() not in description.casefold():
        description = f"{label}\n{description}"
    key = f"compact-{glyph}"
    # State refreshes and retranslation can repeat every frame. Retained vector
    # icons resolve the palette while painting; only a glyph change needs a new
    # icon and animation registration.
    if control.property("compactIconGlyph") != glyph or control.icon().isNull():
        icon = register_icon_motion(themed_icon(key), key, glyph=key)
        control.setProperty("compactIconGlyph", glyph)
        control.setIcon(icon)
    control.setToolTip(description)
    if isinstance(control, QAction):
        control.setText(label)
        return

    shortcut = control.shortcut()
    control.setText("")
    if not shortcut.isEmpty():
        control.setShortcut(shortcut)
    control.setIconSize(QSize(16, 16))
    policy = control.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Fixed)
    control.setSizePolicy(policy)
    control.setAccessibleName(label)
    control.setAccessibleDescription(description)
    if isinstance(control, QToolButton):
        control.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
