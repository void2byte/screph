"""
Модуль истории Undo/Redo.

Содержит менеджер истории и виджеты для навигации.
"""

from .manager import HistoryManager, HistoryState
from .widgets import HistoryToolbar
from .integration import (
    init_history,
    save_to_history,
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
    "undo",
    "redo",
    "can_undo",
    "can_redo",
]
