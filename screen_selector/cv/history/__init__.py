"""
Undo/Redo history module.

Contains the manager of the history and widgets for navigation.
"""

from .manager import HistoryManager, HistoryState
from .widgets import HistoryToolbar
from .integration import (
    init_history,
    save_to_history,
    sync_to_selected_element,
    discard_element_history,
    mark_context_current,
    mark_context_stale,
    mark_context_edit_pending,
    clear_context_edit_pending,
    undo,
    redo,
    can_undo,
    can_redo,
)

__all__ = [
    "HistoryManager",
    "HistoryState",
    "HistoryToolbar",
    "init_history",
    "save_to_history",
    "sync_to_selected_element",
    "discard_element_history",
    "mark_context_current",
    "mark_context_stale",
    "mark_context_edit_pending",
    "clear_context_edit_pending",
    "undo",
    "redo",
    "can_undo",
    "can_redo",
]
