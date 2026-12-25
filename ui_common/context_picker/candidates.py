"""Read-only Qt hit testing for the local feedback picker."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable
from weakref import ref

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QComboBox, QLineEdit, QMenu,
    QRadioButton, QTabBar, QTabWidget, QWidget,
)
from shiboken6 import isValid

from .widget_names import action_path, tab_path, widget_path


def alive(value: object) -> bool:
    try:
        return value is not None and isValid(value)
    except RuntimeError:
        return False


@dataclass(frozen=True)
class Candidate:
    identity: str
    surface_id: str
    key: str
    label: str
    rect: QRect
    enabled: bool
    checked: bool | None
    kind: str
    live_widget: ref[QWidget] | None = field(default=None, compare=False, repr=False)
    live_subject: ref | None = field(default=None, compare=False, repr=False)


class CandidateRegistry:
    """Registered IDs are exact; an ordinary control is named by its path in the window."""

    def __init__(self) -> None:
        self._components: dict[int, tuple[ref[QWidget], str, str | None]] = {}
        self._actions: dict[int, tuple[ref[QAction], str, str | None]] = {}
        self._tabs: dict[tuple[int, int], tuple[ref[QTabWidget], str, str | None]] = {}
        self._session_ids: dict[tuple[object, ...], str] = {}

    def register_component(self, widget: QWidget, component_id: str, label: str | None) -> None:
        self._components[id(widget)] = (ref(widget), component_id, label)

    def register_action(self, action: QAction, component_id: str, label: str | None) -> None:
        self._actions[id(action)] = (ref(action), component_id, label)

    def register_tab(self, tabs: QTabWidget, index: int, component_id: str, label: str | None) -> None:
        self._tabs[(id(tabs), index)] = (ref(tabs), component_id, label)

    def clear_session(self) -> None:
        self._session_ids.clear()

    def clear(self) -> None:
        self.clear_session()
        self._components.clear()
        self._actions.clear()
        self._tabs.clear()

    def _id(self, token: tuple[object, ...], registered: str | None, path: Callable[[], str]) -> str:
        if registered:
            return registered
        if token not in self._session_ids:
            name = key = f"object:{path()}"
            number = 1
            # The same name in two places must not select both of them.
            while key in self._session_ids.values():
                number += 1
                key = f"{name}#{number}"
            self._session_ids[token] = key
        return self._session_ids[token]

    def _component(self, widget: QWidget) -> tuple[str | None, str | None]:
        record = self._components.get(id(widget))
        if record and record[0]() is widget and alive(widget):
            return record[1], record[2]
        return None, None

    def _action(self, action: QAction) -> tuple[str | None, str | None]:
        record = self._actions.get(id(action))
        if record and record[0]() is action and alive(action):
            return record[1], record[2]
        return None, None

    def _tab(self, tabs: QTabWidget, index: int) -> tuple[str | None, str | None]:
        record = self._tabs.get((id(tabs), index))
        if record and record[0]() is tabs and alive(tabs):
            return record[1], record[2]
        return None, None

    def at(self, global_pos: QPoint, surface_id: str,
           widget_hint: QWidget | None = None) -> tuple[Candidate, ...]:
        widget = widget_hint if alive(widget_hint) else QApplication.widgetAt(global_pos)
        if not alive(widget):
            return ()
        # Decorative children are not independent controls. An explicitly
        # registered child or a real editor retains its own selection identity.
        registered, _ = self._component(widget)
        if not registered and not self._kind(widget):
            parent = widget.parentWidget()
            while alive(parent):
                if isinstance(parent, QAbstractButton):
                    widget = parent
                    break
                parent = parent.parentWidget()
        results: list[Candidate] = []
        seen: set[str] = set()

        menu = widget
        while alive(menu) and not isinstance(menu, QMenu):
            menu = menu.parentWidget()
        if isinstance(menu, QMenu):
            action = menu.actionAt(menu.mapFromGlobal(global_pos))
            if alive(action) and not action.isSeparator():
                registered, label = self._action(action)
                key = self._id(("action", id(action)), registered, lambda: action_path(action, menu))
                rect = menu.actionGeometry(action)
                point = menu.mapToGlobal(rect.topLeft())
                results.append(Candidate(f"{surface_id}:{key}", surface_id, key,
                                         label or QApplication.translate("ContextPicker", "Menu item"),
                                         QRect(point, rect.size()), action.isEnabled(),
                                         action.isChecked() if action.isCheckable() else None, "menu_action",
                                         ref(menu), ref(action)))
                seen.add(results[-1].identity)

        bar = widget
        while alive(bar) and not isinstance(bar, QTabBar):
            bar = bar.parentWidget()
        if bar is not None:
            index = bar.tabAt(bar.mapFromGlobal(global_pos))
            tabs = bar.parentWidget()
            if index >= 0 and isinstance(tabs, QTabWidget):
                registered, label = self._tab(tabs, index)
                key = self._id(("tab", id(tabs), index), registered, lambda: tab_path(tabs, index))
                rect = bar.tabRect(index)
                point = bar.mapToGlobal(rect.topLeft())
                results.append(Candidate(f"{surface_id}:{key}", surface_id, key,
                                         label or QApplication.translate("ContextPicker", "Tab"),
                                         QRect(point, rect.size()), bar.isTabEnabled(index),
                                         index == bar.currentIndex(), "tab", ref(bar), ref(tabs.widget(index))))
                seen.add(results[-1].identity)

        current = widget
        depth = 0
        while alive(current) and depth < 32:
            registered, label = self._component(current)
            # A button is the useful default target for an icon or label child.
            kind = self._kind(current)
            if kind or registered or (depth == 0 and not results):
                key = self._id(("widget", id(current)), registered, lambda: widget_path(current))
                identity = f"{surface_id}:{key}"
                if identity not in seen:
                    point = current.mapToGlobal(QPoint(0, 0))
                    checked = current.isChecked() if isinstance(current, QAbstractButton) and current.isCheckable() else None
                    results.append(Candidate(identity, surface_id, key,
                                             label or self._generic_label(kind),
                                             QRect(point, current.size()), current.isEnabled(),
                                             checked, kind or "widget", ref(current)))
                    seen.add(identity)
            current = current.parentWidget()
            depth += 1
        return tuple(results)

    @staticmethod
    def _kind(widget: QWidget) -> str:
        if isinstance(widget, (QCheckBox, QRadioButton)):
            return "choice"
        if isinstance(widget, QAbstractButton):
            return "button"
        if isinstance(widget, QComboBox):
            return "combo"
        if isinstance(widget, QLineEdit):
            return "field"
        if isinstance(widget, QTabWidget):
            return "tabs"
        if isinstance(widget, QMenu):
            return "menu"
        return ""

    @staticmethod
    def _generic_label(kind: str) -> str:
        source = {"choice": "Choice", "button": "Button", "combo": "Combo box",
                  "field": "Text field", "tabs": "Tabs", "menu": "Menu"}.get(kind, "Interface element")
        return QApplication.translate("ContextPicker", source)
