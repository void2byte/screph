"""Find the one live control that :mod:`widget_names` named: the reverse of its paths.

A path is an address only when it leads to exactly one control. No match and several matches
give the same answer, ``None``: a caller must never act on a guessed control.
"""

from __future__ import annotations

from collections.abc import Iterable
import re

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDockWidget, QMenu, QMenuBar, QTabWidget, QToolBar, QWidget

from .widget_names import widget_path

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]{0,95}\Z", re.ASCII)


def is_stable_path(path: str) -> bool:
    """False for places such as ``QToolButton[2]`` or ``tab[1]``: they move with every new control."""
    return bool(path) and all(_NAME.match(part) for part in path.split("/"))


def belongs_to(widget: QWidget, window: QWidget) -> bool:
    """Whether the control is part of this window, not of a dialog that the window has opened."""
    current = widget
    while current is not None and current is not window:
        if current.isWindow() and not isinstance(current, (QMenu, QDockWidget)):
            return False
        current = current.parentWidget()
    return current is window


def named_widgets(window: QWidget, paths: Iterable[str]) -> list[QWidget]:
    """Everything that the lookup of these paths may need, read in one walk through the window.

    A window holds thousands of objects; one walk for each path would be felt.
    """
    names = {name for path in paths for name in path.split("/")[-2:]}
    if not names:
        return []
    pattern = QRegularExpression("^(?:" + "|".join(map(re.escape, sorted(names))) + ")$")
    return window.findChildren(QWidget, pattern)


def find_widget(window: QWidget, path: str, kind: type | tuple[type, ...] = QWidget,
                among: list[QWidget] | None = None) -> QWidget | None:
    """``among`` is the result of :func:`named_widgets` for several paths."""
    if not is_stable_path(path):
        return None
    name = path.rpartition("/")[2]
    found = [item for item in (named_widgets(window, [path]) if among is None else among)
             if isinstance(item, kind) and item.objectName() == name
             and belongs_to(item, window) and widget_path(item) == path]
    return found[0] if len(found) == 1 else None


def find_action(window: QWidget, path: str,
                among: list[QWidget] | None = None) -> tuple[QWidget, QAction] | None:
    """Return the menu or tool bar and its command."""
    place, _, name = path.rpartition("/")
    holder = find_widget(window, place, (QMenu, QMenuBar, QToolBar), among)
    if holder is None or not is_stable_path(name):
        return None
    found = [action for action in holder.actions() if action.objectName() == name]
    return (holder, found[0]) if len(found) == 1 else None


def find_tab(window: QWidget, path: str,
             among: list[QWidget] | None = None) -> tuple[QTabWidget, QWidget] | None:
    """Return the tabs and the page: the number of a page changes when another one is added."""
    place, _, name = path.rpartition("/")
    tabs = find_widget(window, place, QTabWidget, among)
    if tabs is None or not is_stable_path(name):
        return None
    found = [page for page in map(tabs.widget, range(tabs.count())) if page.objectName() == name]
    return (tabs, found[0]) if len(found) == 1 else None
