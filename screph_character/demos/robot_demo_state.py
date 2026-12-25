"""State retained by the short tray/logging character demonstration.

This adapter observes only the controls shown by that route. Settings are
evidence, never restoration targets: the tour points at them without editing.
Qt parents continue to own every widget; retained wrappers are checked before
use, including when cleanup follows deletion of a page or the host window.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtWidgets import QApplication, QAbstractScrollArea, QWidget
from shiboken6 import isValid


_PAGE_CONTROLS = {
    "tray_app_tab": {
        "autostart_checkbox": "isChecked",
        "save_dir_edit": "text",
    },
    "logging_settings_tab": {
        "root_level_combo": "currentData",
        "log_to_file_checkbox": "isChecked",
        "console_enabled_checkbox": "isChecked",
    },
}


@dataclass(frozen=True)
class _ObservedControl:
    widget: QWidget
    getter: str
    before: object


class DemoUiState:
    """Capture presentation state before the demo changes the host window.

    Call ``watch_page(attr, page)`` immediately after navigation first creates
    a route page. It is idempotent for that page and keeps its original baseline.
    Stop the presenter/cursor, call ``restore()``, then obtain ``evidence()``
    after deferred cleanup and normal Qt layout/focus events have settled.
    """

    def __init__(self, host: QWidget):
        if not isinstance(host, QWidget) or not isValid(host):
            raise ValueError("The demo requires a live host widget")
        self._host = host
        self._nav = host.nav_list
        self._row = self._nav.currentRow()
        self._geometry = QByteArray(host.saveGeometry())
        self._window_state = host.windowState()
        self._focus = self._owned_focus()
        self._focus_path = self._widget_path(self._focus) if self._focus else None
        self._pages: dict[str, QWidget] = {}
        self._scrolls: dict[str, _ObservedControl] = {}
        self._settings: dict[str, _ObservedControl] = {}
        self._restoration_errors: list[str] = []
        self._restored = False
        self._window_before = self._window_snapshot()
        self._watch_scrolls(host)
        for attr in _PAGE_CONTROLS:
            page = getattr(host, attr, None)
            if page is not None:
                self.watch_page(attr, page)

    def _owned(self, widget: QWidget | None) -> bool:
        return (isinstance(widget, QWidget) and isValid(widget) and isValid(self._host)
                and (widget is self._host or self._host.isAncestorOf(widget)))

    def _owned_focus(self) -> QWidget | None:
        focus = QApplication.focusWidget()
        return focus if self._owned(focus) else None

    def _widget_path(self, widget: QWidget) -> str:
        """Prefer concrete owner attributes; use Qt child paths for scroll areas."""
        scopes = [("host", self._host)]
        scopes.extend((f"host.{attr}", page) for attr in _PAGE_CONTROLS
                      if isinstance(page := getattr(self._host, attr, None), QWidget)
                      and isValid(page))
        for path, scope in scopes:
            if widget is scope:
                return path
            attr = next((name for name, value in vars(scope).items()
                         if not name.startswith("_") and value is widget), None)
            if attr is not None:
                return path + "." + attr
        chain = []
        current = widget
        while current is not self._host:
            scope_path = next((path for path, scope in scopes if current is scope), None)
            if scope_path is not None:
                return scope_path + "".join("." + part for part in reversed(chain))
            parent = current.parentWidget()
            if parent is None:
                return "outside_host"
            # Attribute names identify nested controls without translated text.
            attr = next((name for name, value in vars(parent).items()
                         if not name.startswith("_") and value is current), None)
            if attr is None:
                class_name = current.metaObject().className()
                name = current.objectName()
                siblings = [child for child in parent.children()
                            if isinstance(child, QWidget)
                            and child.metaObject().className() == class_name
                            and child.objectName() == name]
                index = next(i for i, child in enumerate(siblings) if child is current)
                attr = f"{name or class_name}[{index}]"
            chain.append(attr)
            current = parent
        return "host" + "".join("." + part for part in reversed(chain))

    def _window_snapshot(self) -> dict:
        rect = self._host.geometry()
        return {"geometry": [rect.x(), rect.y(), rect.width(), rect.height()],
                "saved_geometry": bytes(self._host.saveGeometry()).hex(),
                "window_state": self._host.windowState().value}

    def _watch_scrolls(self, scope: QWidget) -> None:
        areas = scope.findChildren(QAbstractScrollArea)
        if isinstance(scope, QAbstractScrollArea):
            areas.insert(0, scope)
        for area in areas:
            # Combo popup views are QObject descendants but belong to their own
            # transient window. Retain scroll state only for the persistent host UI.
            if not self._owned(area) or area.window() is not self._host.window():
                continue
            for orientation, bar in (("horizontal", area.horizontalScrollBar()),
                                     ("vertical", area.verticalScrollBar())):
                if not self._owned(bar) or bar.window() is not self._host.window():
                    continue
                if any(control.widget is bar for control in self._scrolls.values()):
                    continue
                path = self._widget_path(area) + f".{orientation}ScrollBar"
                self._scrolls[path] = _ObservedControl(bar, "value", bar.value())

    def watch_page(self, attr: str, page: QWidget) -> None:
        """Retain a page baseline once, including pages already open at start."""
        if attr not in _PAGE_CONTROLS:
            raise ValueError(f"Page is outside the character demo route: {attr}")
        if attr in self._pages:
            if self._pages[attr] is not page:
                raise ValueError(f"The watched demo page was replaced: {attr}")
            return
        if not self._owned(page) or getattr(self._host, attr, None) is not page:
            raise ValueError(f"The demo page is not owned by host.{attr}")
        controls = {}
        for name, getter in _PAGE_CONTROLS[attr].items():
            widget = getattr(page, name)
            if not self._owned(widget):
                raise ValueError(f"The demo control is unavailable: host.{attr}.{name}")
            controls[f"host.{attr}.{name}"] = _ObservedControl(
                widget, getter, getattr(widget, getter)())
        self._pages[attr] = page
        self._settings.update(controls)
        self._watch_scrolls(page)

    def restore(self) -> list[str]:
        """Restore presentation changes and retain failures for the report."""
        if self._restored:
            return list(self._restoration_errors)
        self._restored = True

        def apply(path, widget, callback):
            if not self._owned(widget):
                self._restoration_errors.append(f"{path}: widget deleted or no longer owned by host")
                return
            try:
                if callback() is False:
                    self._restoration_errors.append(f"{path}: restoration rejected")
            except Exception as exc:
                self._restoration_errors.append(f"{path}: {type(exc).__name__}: {exc}")

        apply("host.nav_list", self._nav,
              lambda: self._nav.setCurrentRow(self._row)
              if self._nav.currentRow() != self._row else None)
        apply("host.saved_geometry", self._host,
              lambda: self._host.restoreGeometry(self._geometry)
              if self._host.saveGeometry() != self._geometry else None)
        apply("host.window_state", self._host,
              lambda: self._host.setWindowState(self._window_state)
              if self._host.windowState() != self._window_state else None)
        # Restoring navigation/geometry can scroll controls into view. Focus first,
        # then restore all recorded offsets after those synchronous effects.
        if self._focus is not None:
            apply(self._focus_path, self._focus,
                  lambda: self._focus.setFocus(Qt.FocusReason.OtherFocusReason)
                  if self._owned_focus() is not self._focus else None)
        else:
            focus = self._owned_focus()
            if focus is not None:
                apply("host.focus", focus, focus.clearFocus)
        for path, control in self._scrolls.items():
            apply(path, control.widget,
                  lambda control=control: control.widget.setValue(control.before)
                  if control.widget.value() != control.before else None)
        return list(self._restoration_errors)

    def evidence(self) -> dict:
        """Read actual current values; return JSON data without QObject wrappers."""
        errors = list(self._restoration_errors)

        def read(path, widget, getter):
            if not self._owned(widget):
                errors.append(f"{path}: widget deleted or no longer owned by host")
                return None
            try:
                return getter()
            except Exception as exc:
                errors.append(f"{path}: {type(exc).__name__}: {exc}")
                return None

        before = {"navigation_row": self._row, "window": self._window_before,
                  "focus": self._focus_path,
                  "scroll_positions": {path: item.before for path, item in self._scrolls.items()},
                  "settings": {path: item.before for path, item in self._settings.items()}}
        focus = self._owned_focus()
        after = {"navigation_row": read("host.nav_list", self._nav,
                                        lambda: self._nav.currentRow()),
                 "window": read("host.window", self._host, self._window_snapshot),
                 "focus": self._widget_path(focus) if focus is not None else None,
                 "scroll_positions": {}, "settings": {}}
        for section, controls in (("scroll_positions", self._scrolls),
                                  ("settings", self._settings)):
            for path, item in controls.items():
                widget = item.widget
                if section == "settings":
                    _, attr, name = path.split(".", 2)
                    page = getattr(self._host, attr, None) if isValid(self._host) else None
                    widget = (getattr(page, name, None)
                              if isinstance(page, QWidget) and isValid(page) else None)
                    if page is not self._pages[attr] or widget is not item.widget:
                        errors.append(f"{path}: watched page or control was replaced or deleted")
                after[section][path] = read(
                    path, widget, lambda widget=widget, item=item: getattr(widget, item.getter)())
        differences = []

        def compare(path, initial, current):
            if isinstance(initial, dict) and isinstance(current, dict):
                for key in initial:
                    compare(f"{path}.{key}" if path else key, initial[key], current.get(key))
            elif initial != current:
                differences.append({"path": path, "before": initial, "after": current})

        compare("", before, after)
        return {"before": before, "after": after,
                "settings_changed": before["settings"] != after["settings"],
                "restored": self._restored,
                "restoration_errors": list(dict.fromkeys(errors)),
                "differences": differences}
