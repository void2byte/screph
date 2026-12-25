"""Resolve an existing Code view from the observed task's exact delivery."""

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QAbstractScrollArea, QWidget
from shiboken6 import isValid


def code_presentation_host(selector: QWidget, observation: dict) -> QWidget | None:
    """The Selector remains the lifetime owner, even when this view closes."""
    arguments = observation.get("arguments") or {}
    delivery_id = str(arguments.get("delivery_id") or "")
    if not delivery_id:
        return None
    receipt = arguments.get("saved_receipt") or {}
    for dialog in reversed(getattr(selector, "_codex_session_dialogs", ())):
        if not isinstance(dialog, QWidget) or not isValid(dialog) or not dialog.isVisible():
            continue
        session = getattr(dialog, "session", None)
        claimed = getattr(session, "claimed", None)
        delivery = getattr(claimed, "delivery", None)
        if str(getattr(delivery, "delivery_id", "")) != delivery_id:
            continue
        task = getattr(getattr(getattr(session, "preparation", None), "intent", None), "task", None)
        if any(str(getattr(task, field, "")) != str(receipt[field])
               for field in ("project_id", "generation_id") if field in receipt):
            continue
        return dialog.window()
    return None


def code_focus_rect(host: QWidget, overlay: QWidget) -> QRect:
    """Avoid a known control/caret, while a maximized Code view stays usable."""
    focus = host.focusWidget()
    if (focus is None or not isValid(focus) or not focus.isVisible() or focus is host
            or focus is overlay or overlay.isAncestorOf(focus)):
        return QRect()
    if isinstance(focus, QAbstractScrollArea) and callable(getattr(focus, "cursorRect", None)):
        return focus.cursorRect().translated(focus.viewport().mapToGlobal(QPoint()))
    return QRect(focus.mapToGlobal(QPoint()), focus.size())
