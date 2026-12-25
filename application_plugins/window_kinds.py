"""Stable names of the program's windows.

``surface_id`` of a window holds a new random part in every run and two window classes are both
called ``MainWindow``, so a saved view adjustment names the kind of its window instead.
"""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)

WINDOW_KIND = "screphWindowKind"
WINDOW_KINDS = ("selector", "settings", "code", "runtime", "project_map", "agent")
# Every adjustment can be undone from the settings window, so nothing may change it.
CLOSED_KINDS = frozenset({"settings"})


def window_kind(window) -> str:
    return str(window.property(WINDOW_KIND) or "")


def is_adjustable(window) -> bool:
    return window_kind(window) in WINDOW_KINDS and window_kind(window) not in CLOSED_KINDS


def _has_adjustments(settings_manager) -> bool:
    from runtime.program_changes.startup import current

    if current().view_records():
        return True
    if settings_manager is None:
        return False
    from .settings_schema import VIEW_ADJUSTMENTS_KEY

    try:
        own = settings_manager.get_setting(VIEW_ADJUSTMENTS_KEY, [])
    except Exception:  # an unreadable setting must not keep a window from opening
        logger.warning("View adjustments are not readable", exc_info=True)
        return False
    return isinstance(own, list) and bool(own)


def mark_window(window, kind: str, settings_manager=None, *, refresh_on=()) -> None:
    """Name the window for view adjustments; one line in the constructor of the window.

    ``refresh_on`` are signals after which the owner has rewritten its controls, for example a
    finished change of mode. Without adjustments only the name is stored.
    """
    window.setProperty(WINDOW_KIND, kind)
    if refresh_on:
        window._view_refresh_signals = tuple(refresh_on)
    if kind in CLOSED_KINDS:
        return
    loaded = sys.modules.get(f"{__package__}.view_adjustments")
    if loaded is not None and loaded.running():
        loaded.view_adjustments().watch(window)
    elif _has_adjustments(settings_manager):
        from .view_adjustments import view_adjustments

        view_adjustments(settings_manager).watch(window)
