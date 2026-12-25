"""Read and apply the persisted Canvas cursor-hints preference."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QApplication

CURSOR_HINTS_SETTING_KEY = "selector.canvas.cursor_hints_enabled"
CURSOR_HINTS_DEFAULT = True


def read_cursor_hints_enabled(settings_manager: Any) -> bool:
    if settings_manager is None:
        return CURSOR_HINTS_DEFAULT
    return bool(
        settings_manager.get_setting(
            CURSOR_HINTS_SETTING_KEY,
            CURSOR_HINTS_DEFAULT,
            expected_type=bool,
        )
    )


def apply_cursor_hints_to_window(window: Any, enabled: bool) -> None:
    """Apply one preference value to the window's primary and replica Canvases."""

    views = []
    primary_view = getattr(window, "canvas_view", None)
    if primary_view is not None:
        views.append(primary_view)

    workspace = getattr(window, "canvas_workspace", None)
    panes = getattr(workspace, "panes", None)
    if callable(panes):
        for pane in panes():
            view = getattr(pane, "canvas_view", None)
            if view is not None:
                views.append(view)

    setter = "set_cursor_hints_enabled"
    seen: set[int] = set()
    for view in views:
        if id(view) in seen:
            continue
        seen.add(id(view))
        apply = getattr(view, setter, None)
        if callable(apply):
            apply(bool(enabled))


def apply_cursor_hints_to_open_windows(enabled: bool) -> None:
    """Apply the setting immediately to every open Selector window."""

    app = QApplication.instance()
    if app is None:
        return
    for window in app.topLevelWidgets():
        apply_cursor_hints_to_window(window, enabled)
