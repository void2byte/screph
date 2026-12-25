"""Non-executing actions for the exact QWidget captured by the UI picker."""

from dataclasses import replace
from datetime import datetime, timezone
import json
from uuid import uuid4
from weakref import ref

from PySide6.QtCore import QTimer, QRect
from PySide6.QtWidgets import QAbstractButton, QTabWidget

from .actions import ObservationActions
from .candidates import alive
from .captions import program_caption
from .contracts import CAPTION_KINDS, Observation, Rect, TargetRef
from .owner_capture import global_rect
from ui_common.highlight_overlay import HighlightOverlay


def _caption(candidate):
    """Read once for the chosen object; pointing at objects does not search the catalogs."""
    if candidate.kind not in CAPTION_KINDS or candidate.live_widget is None:
        return None
    widget = candidate.live_widget()
    subject = candidate.live_subject() if candidate.live_subject is not None else None
    if not alive(widget):
        return None
    if candidate.kind in ("button", "choice"):
        return program_caption(widget.text())
    if not alive(subject):
        return None
    if candidate.kind == "menu_action":
        return program_caption(subject.text())
    tabs = widget.parentWidget()
    index = tabs.indexOf(subject) if isinstance(tabs, QTabWidget) else -1
    return program_caption(tabs.tabText(index)) if index >= 0 else None


def ui_snapshot(candidate):
    rect = candidate.rect
    properties = {"enabled": candidate.enabled, "kind": candidate.kind}
    if candidate.checked is not None:
        properties["checked"] = candidate.checked
    caption = _caption(candidate)
    if caption is not None:
        properties["caption"] = caption
    return Observation(uuid4().hex,
                       TargetRef("ui", candidate.surface_id, candidate.key),
                       candidate.surface_id, datetime.now(timezone.utc).isoformat(), candidate.label,
                       Rect(rect.x(), rect.y(), max(1, rect.width()), max(1, rect.height())),
                       json.dumps(properties, ensure_ascii=False))


def widget_actions(candidate, window):
    if candidate.live_widget is None:
        return None
    window_ref, widget_ref = ref(window), candidate.live_widget

    def read():
        owner, widget = window_ref(), widget_ref()
        current = widget
        for _ in range(64):
            if not alive(current) or current is owner:
                break
            current = current.parent()
        if not alive(owner) or not alive(widget) or current is not owner:
            raise ValueError("The original interface owner is unavailable")
        rect = global_rect(widget)
        checked = widget.isChecked() if isinstance(widget, QAbstractButton) and widget.isCheckable() else None
        enabled = widget.isEnabled()
        if candidate.kind == "menu_action":
            action = candidate.live_subject() if candidate.live_subject else None
            if not alive(action) or action not in widget.actions() or not action.isVisible():
                raise ValueError("The original menu action is unavailable")
            local = widget.actionGeometry(action).intersected(widget.rect())
            enabled, checked = action.isEnabled(), action.isChecked() if action.isCheckable() else None
        elif candidate.kind == "tab":
            page = candidate.live_subject() if candidate.live_subject else None
            tabs = widget.parentWidget()
            index = tabs.indexOf(page) if alive(page) and isinstance(tabs, QTabWidget) else -1
            if index < 0 or not widget.isTabVisible(index):
                raise ValueError("The original tab is unavailable")
            local = widget.tabRect(index).intersected(widget.rect())
            enabled, checked = widget.isTabEnabled(index), widget.currentIndex() == index
        else:
            local = None
        if local is not None:
            if local.isEmpty():
                raise ValueError("The original UI target is no longer visible")
            rect = QRect(widget.mapToGlobal(local.topLeft()), local.size())
        return widget, replace(candidate, rect=rect, enabled=enabled, checked=checked)

    def reveal():
        widget, current = read()
        owner = widget.window()
        owner.raise_()
        owner.activateWindow()
        overlay = HighlightOverlay(owner)
        overlay.setObjectName("feedbackRevealedObject")
        overlay.set_highlights(QRect(current.rect), ())
        QTimer.singleShot(1200, overlay.deleteLater)

    def refresh():
        _, current = read()
        return ui_snapshot(current)

    return ObservationActions(reveal=reveal, refresh=refresh)
