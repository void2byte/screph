"""Always-visible switches for the docks around the Canvas.

The docks keep their own visibility: every switch only mirrors and triggers
the dock's existing view action, so the menu, the shortcut and the saved
window state stay the single source. Hiding a panel hands the keyboard back
to the Canvas instead of leaving focus inside a hidden widget.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QHBoxLayout, QToolButton, QWidget
from shiboken6 import isValid

from ui_common.icons import themed_icon

# (key, dock attribute, view action attribute, glyph when the side is unknown)
PANELS = (
    ("tools", "tools_dock", "_selector_tools_dock_action", "panel_left"),
    ("capture", "capture_dock", "_selector_capture_dock_action", "panel_bottom"),
    ("info", "info_dock", "_selector_info_dock_action", "panel_right"),
)
_AREA_GLYPHS = {
    Qt.DockWidgetArea.LeftDockWidgetArea: "panel_left",
    Qt.DockWidgetArea.RightDockWidgetArea: "panel_right",
    Qt.DockWidgetArea.BottomDockWidgetArea: "panel_bottom",
    Qt.DockWidgetArea.TopDockWidgetArea: "panel_top",
}


class PanelSwitch(QToolButton):
    """One dock's view action as a compact button; the action owns the state."""

    def __init__(self, key, main_window, dock, action, fallback_glyph, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorPanelToggle_" + key)
        self._window, self._dock, self._action = main_window, dock, action
        self._fallback_glyph = fallback_glyph
        self._glyph = ""
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setIconSize(QSize(16, 16))
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setChecked(action.isChecked())
        # ``clicked`` is the user's request; the action reports the result.
        self.clicked.connect(action.trigger)
        action.toggled.connect(self._on_action_toggled)
        action.changed.connect(self.refresh_text)
        dock.dockLocationChanged.connect(self.refresh_icon)
        dock.topLevelChanged.connect(self.refresh_icon)
        self.refresh_icon()
        self.refresh_text()

    @property
    def glyph(self) -> str:
        return self._glyph

    def refresh_icon(self, *_args) -> None:
        area = self._window.dockWidgetArea(self._dock)
        glyph = _AREA_GLYPHS.get(area, self._fallback_glyph)
        if glyph != self._glyph:
            self._glyph = glyph
            self.setIcon(themed_icon(glyph))

    def refresh_text(self) -> None:
        action = self._action
        text = action.text().replace("&", "")
        shortcut = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        tooltip = f"{text} ({shortcut})" if shortcut else text
        self.setEnabled(action.isEnabled())
        self.setToolTip(tooltip)
        self.setAccessibleName(text)
        self.setAccessibleDescription(tooltip)

    def _on_action_toggled(self, shown: bool) -> None:
        self.setChecked(shown)
        if not shown:
            self._return_focus_to_canvas()

    def _return_focus_to_canvas(self) -> None:
        dock = self._dock
        focus = QApplication.focusWidget()
        if focus is not None and isValid(focus) and focus is not dock and not dock.isAncestorOf(focus):
            return
        workspace = getattr(self._window, "canvas_workspace", None)
        pane = workspace.active_pane() if workspace is not None else None
        if pane is not None and isValid(pane):
            pane.setFocus(Qt.FocusReason.OtherFocusReason)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh_text()


class PanelToggles(QWidget):
    def __init__(self, main_window, parent=None) -> None:
        super().__init__(parent or main_window)
        self.setObjectName("selectorPanelToggles")
        self.buttons: dict[str, PanelSwitch] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        for key, dock_name, action_name, fallback_glyph in PANELS:
            button = PanelSwitch(
                key, main_window, getattr(main_window, dock_name),
                getattr(main_window, action_name), fallback_glyph, self,
            )
            layout.addWidget(button)
            self.buttons[key] = button
