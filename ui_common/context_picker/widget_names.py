"""Names of ordinary controls that a developer can find in the source code.

Only names given by the program are read: ``objectName`` limited to an ASCII identifier and
the class name. Captions and values may contain user data and stay with their owners.
"""

import re

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QTabWidget, QWidget

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]{0,95}\Z")
MAX_PARTS = 6


def _own_name(value) -> str:
    name = value.objectName()
    return name if _NAME.match(name) and not name.startswith("qt_") else ""


def _position(value, siblings) -> str:
    """Class and place among the unnamed controls of the same class: ``QToolButton[2]``."""
    kind = value.metaObject().className()
    same = [item for item in siblings
            if item.metaObject().className() == kind and not _own_name(item)]
    index = next((number for number, item in enumerate(same, start=1) if item is value), 0)
    return f"{kind}[{index}]" if index else kind


def widget_path(widget: QWidget) -> str:
    """Return the named parents of the control inside its window, then the control itself."""
    parent = widget.parentWidget()
    siblings = () if parent is None else [
        item for item in parent.children() if isinstance(item, QWidget)]
    parts = [_own_name(widget) or _position(widget, siblings)]
    while parent is not None and not widget.isWindow() and len(parts) < MAX_PARTS:
        name = _own_name(parent)
        if name:
            parts.append(name)
        if parent.isWindow():
            break
        parent = parent.parentWidget()
    return "/".join(reversed(parts))


def action_path(action: QAction, menu: QWidget) -> str:
    return f"{widget_path(menu)}/{_own_name(action) or _position(action, menu.actions())}"


def tab_path(tabs: QTabWidget, index: int) -> str:
    page = tabs.widget(index)
    return f"{widget_path(tabs)}/{(_own_name(page) if page is not None else '') or f'tab[{index + 1}]'}"
