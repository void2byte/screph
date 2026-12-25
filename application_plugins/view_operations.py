"""Reversible Qt operations of view adjustments.

An operation remembers what the owner had set and gives it back only while the control still
holds the adjusted value: a value that the owner has set since then is never overwritten.
Nothing here changes geometry, enabled state or ownership.
"""

from __future__ import annotations

from collections import deque
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractButton, QDockWidget, QGroupBox, QMenu, QStackedWidget, QTabWidget,
                               QToolBar, QToolButton, QWidget)
from shiboken6 import isValid

from ui_common.context_picker.widget_lookup import find_action, find_tab, find_widget

from . import view_rules as rules

# An owner that keeps setting its own value would make the control flicker for ever.
_CONTEST_TIMES, _CONTEST_SECONDS = 6, 3.0


class AdjustmentRefused(ValueError):
    """``code`` is one of the codes of view_rules."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _escaped(text: str) -> str:
    return text.replace("&", "&&")


def plain_caption(text: str) -> str:
    """The caption without the mark of its shortcut letter."""
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&").strip()


class _Command:
    """A command of a menu or of a tool bar."""

    def __init__(self, action: QAction, holder: QWidget) -> None:
        self.action, self.holder = action, holder

    def alive(self) -> bool:
        return isValid(self.action) and isValid(self.holder)

    def visible(self) -> bool:
        return self.action.isVisible()

    def set_visible(self, value: bool) -> None:
        self.action.setVisible(value)

    def text(self) -> str:
        return self.action.text()

    def set_text(self, value: str) -> None:
        self.action.setText(value)

    def refusal(self, window: QWidget, operation: str) -> str:
        menu = self.action.menu()
        return rules.widget_refusal(window, menu, operation) if menu is not None else ""


class _Tab:
    def __init__(self, tabs: QTabWidget, page: QWidget) -> None:
        self.tabs, self.page = tabs, page

    def alive(self) -> bool:
        return isValid(self.tabs) and isValid(self.page) and self.tabs.indexOf(self.page) >= 0

    def visible(self) -> bool:
        return self.tabs.isTabVisible(self.tabs.indexOf(self.page))

    def set_visible(self, value: bool) -> None:
        self.tabs.setTabVisible(self.tabs.indexOf(self.page), value)

    def text(self) -> str:
        return self.tabs.tabText(self.tabs.indexOf(self.page))

    def set_text(self, value: str) -> None:
        self.tabs.setTabText(self.tabs.indexOf(self.page), value)

    def refusal(self, window: QWidget, operation: str) -> str:
        return rules.widget_refusal(window, self.page, operation)


class _Widget:
    def __init__(self, widget: QWidget) -> None:
        self.widget = widget

    def alive(self) -> bool:
        return isValid(self.widget)

    def bar_action(self) -> QAction | None:
        """A tool bar shows and hides its controls through their actions."""
        bar = self.widget.parentWidget()
        if not isinstance(bar, QToolBar):
            return None
        return next((action for action in bar.actions() if bar.widgetForAction(action) is self.widget), None)

    def visible(self) -> bool:
        action = self.bar_action()
        return not self.widget.isHidden() if action is None else action.isVisible()

    def set_visible(self, value: bool) -> None:
        action = self.bar_action()
        (self.widget if action is None else action).setVisible(value)

    def text(self) -> str:
        if isinstance(self.widget, QAbstractButton):
            return self.widget.text()
        return self.widget.title() if isinstance(self.widget, QGroupBox) else ""

    def set_text(self, value: str) -> None:
        # A screen reader must not read the old caption.
        same = self.widget.accessibleName() == plain_caption(self.text())
        (self.widget.setTitle if isinstance(self.widget, QGroupBox) else self.widget.setText)(value)
        if same and self.widget.accessibleName():
            self.widget.setAccessibleName(plain_caption(value))

    def refusal(self, window: QWidget, operation: str) -> str:
        if operation == "hide" and isinstance(self.widget.parentWidget(), (QStackedWidget, QDockWidget)):
            return rules.WINDOW_PART  # an empty place would stay; the tab or the dock is the control
        return rules.widget_refusal(window, self.widget, operation)


def locate(window: QWidget, target: str, path: str, among=None) -> _Command | _Tab | _Widget | None:
    if target == "action":
        found = find_action(window, path, among)
        return _Command(found[1], found[0]) if found else None
    if target == "tab":
        found = find_tab(window, path, among)
        return _Tab(*found) if found else None
    widget = find_widget(window, path, among=among)
    if isinstance(widget, QMenu):
        return _Command(widget.menuAction(), widget)
    return _Widget(widget) if widget is not None else None


def caption_of(control) -> str:
    """What a person calls the control: its caption, its name for a screen reader or its hint."""
    text = plain_caption(control.text())
    if not text and isinstance(control, _Widget):
        text = control.widget.accessibleName() or control.widget.toolTip().partition("\n")[0]
    return text


class _Operation:
    """One adjustment of one live control."""

    def __init__(self, control, value) -> None:
        self.control, self.value = control, value
        self.original = caption_of(control)
        self.contested = self._changed = False
        self._times = deque(maxlen=_CONTEST_TIMES)

    def alive(self) -> bool:
        return self.control.alive()

    def apply(self) -> None:
        if self.contested or self.holds():
            return
        self._times.append(monotonic())
        if len(self._times) == _CONTEST_TIMES and self._times[-1] - self._times[0] < _CONTEST_SECONDS:
            self.contested = True  # leave the value of the owner
            return
        self._changed = True
        self.change()

    def undo(self) -> None:
        # A control that already was as the record asks belongs to its owner.
        if self._changed and self.alive() and self.holds():
            self.restore()

    def holds(self) -> bool: ...
    def change(self) -> None: ...
    def restore(self) -> None: ...


class _Hide(_Operation):
    def holds(self) -> bool:
        return not self.control.visible()

    def change(self) -> None:
        self.control.set_visible(False)

    def restore(self) -> None:
        self.control.set_visible(True)


class _Rename(_Operation):
    def __init__(self, control, value) -> None:
        super().__init__(control, _escaped(value))
        button = control.widget if isinstance(control, _Widget) else None
        only_icon = (isinstance(button, QToolButton) and not button.icon().isNull()
                     and button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly)
        if only_icon or not plain_caption(control.text()):
            raise AdjustmentRefused(rules.NO_CAPTION)
        self._before = control.text()

    def holds(self) -> bool:
        return self.control.text() == self.value

    def change(self) -> None:
        self._before = self.control.text()
        self.original = plain_caption(self._before)
        self.control.set_text(self.value)

    def restore(self) -> None:
        self.control.set_text(self._before)


class _MinWidth(_Operation):
    def __init__(self, control, value) -> None:
        super().__init__(control, value)
        self._before = (control.widget.minimumWidth(), control.widget.maximumWidth())

    def holds(self) -> bool:
        return self.control.widget.minimumWidth() == self.value

    def change(self) -> None:
        widget = self.control.widget
        self._before = (widget.minimumWidth(), widget.maximumWidth())
        widget.setMinimumWidth(self.value)
        if widget.maximumWidth() < self.value:
            widget.setMaximumWidth(self.value)

    def restore(self) -> None:
        self.control.widget.setMinimumWidth(self._before[0])
        if self.control.widget.maximumWidth() == self.value:
            self.control.widget.setMaximumWidth(self._before[1])


def make_operation(window: QWidget, control, record: dict) -> _Operation:
    """Raise :class:`AdjustmentRefused` when the control must not or cannot be changed this way."""
    name, value = record["operation"], record["value"]
    code = rules.refusal(record) or control.refusal(window, name)
    if code:
        raise AdjustmentRefused(code)
    if name == "hide":
        return _Hide(control, value)
    if name == "rename":
        return _Rename(control, value)
    if not isinstance(control, _Widget):
        raise AdjustmentRefused(rules.WINDOW_PART)  # a command and a tab have no width of their own
    return _MinWidth(control, value)
