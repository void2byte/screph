"""Uniform controls of the timeline header.

Every command is a flat 16 px icon button of one size. Commands of one purpose
stand close together in a group; the header keeps a wider gap between groups,
so the strip reads as groups without separator lines that would break when the
flow wraps.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QMenu, QToolButton, QWidget

from ui_common.compact_icons import set_compact_icon

GROUP_INNER_SPACING = 1

# A host action with this property set to "menu" is listed in the view menu of
# the strip instead of getting its own button.
ACCESSORY_PLACEMENT_PROPERTY = "timelineAccessoryPlacement"


def tool_button(parent: QWidget, object_name: str, *, checkable: bool = False) -> QToolButton:
    button = QToolButton(parent)
    button.setObjectName(object_name)
    button.setAutoRaise(True)
    button.setCheckable(checkable)
    button.setIconSize(QSize(16, 16))
    return button


def menu_button(parent: QWidget, object_name: str) -> QToolButton:
    """A button whose click opens its own menu; tooltips of the items are shown."""
    button = tool_button(parent, object_name)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(button)
    menu.setToolTipsVisible(True)
    button.setMenu(menu)
    return button


def control_group(parent: QWidget, controls, object_name: str = "") -> QWidget:
    group = QWidget(parent)
    if object_name:
        group.setObjectName(object_name)
    layout = QHBoxLayout(group)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(GROUP_INNER_SPACING)
    for control in controls:
        layout.addWidget(control)
    return group


def set_icon_with_text(button: QToolButton, text: str, label: str, *, glyph: str,
                       tooltip: str | None = None) -> None:
    """Show a value next to the glyph, e.g. the playback speed or a count.

    The header refreshes on every frame of playback; an unchanged presentation
    must not touch the button, or its layout is invalidated each time.
    """
    presentation = (text, label, glyph, tooltip)
    if getattr(button, "_timeline_presentation", None) == presentation:
        return
    button._timeline_presentation = presentation
    set_compact_icon(button, label, glyph=glyph, tooltip=tooltip)
    button.setToolButtonStyle(
        Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
        else Qt.ToolButtonStyle.ToolButtonIconOnly)
    button.setText(text)
