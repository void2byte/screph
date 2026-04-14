"""
История обработки с поддержкой Undo/Redo.

Содержит классы для хранения истории результатов обработки
и навигации по ней.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Any, Optional
from uuid import uuid4
import numpy as np

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap, QImage

from ..utils import get_logger

logger = get_logger(__name__)


@dataclass
class HistoryState:
    """Состояние истории обработки."""

    id: str = field(default_factory=lambda: str(uuid4())[:8])
    timestamp: datetime = field(default_factory=datetime.now)
    mode: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    mask: Optional[np.ndarray] = None
    contours: Optional[List[np.ndarray]] = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    thumbnail: Optional[QPixmap] = None
    description: str = ""

    @property
    def display_name(self) -> str:
        """Отображаемое имя для UI."""
        time_str = self.timestamp.strftime("%H:%M:%S")
        return f"[{time_str}] {self.mode}"

    @property
    def short_name(self) -> str:
        """Короткое имя."""
        return self.mode or "Unknown"

    def create_thumbnail(self, preview: QImage, size: int = 48) -> None:
        """Создать миниатюру из превью."""
        if preview is not None and not preview.isNull():
            from PySide6.QtCore import Qt

            self.thumbnail = QPixmap.fromImage(preview).scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )


class HistoryManager(QObject):
    """
    Менеджер истории с поддержкой Undo/Redo.

    Signals:
        history_changed: История изменилась
        state_restored: Состояние восстановлено (HistoryState)
    """

    history_changed = Signal()
    state_restored = Signal(object)  # HistoryState

    def __init__(self, max_size: int = 20, parent=None):
        super().__init__(parent)
        self._history: List[HistoryState] = []
        self._current_index: int = -1
        self._max_size = max_size

    def push(self, state: HistoryState) -> None:
        """
        Добавить состояние в историю.

        При добавлении после undo удаляет всю redo-историю.
        """
        # Удалить всё после текущего индекса
        if self._current_index < len(self._history) - 1:
            self._history = self._history[: self._current_index + 1]

        # Добавить новое состояние
        self._history.append(state)
        self._current_index = len(self._history) - 1

        # Ограничить размер
        while len(self._history) > self._max_size:
            self._history.pop(0)
            self._current_index -= 1

        logger.debug(f"History push: {state.display_name}, total={len(self._history)}")
        self.history_changed.emit()

    def undo(self) -> Optional[HistoryState]:
        """Отменить последнее действие."""
        if not self.can_undo():
            return None

        self._current_index -= 1
        state = self._history[self._current_index]

        logger.debug(f"History undo: {state.display_name}")
        self.state_restored.emit(state)
        self.history_changed.emit()
        return state

    def redo(self) -> Optional[HistoryState]:
        """Повторить отменённое действие."""
        if not self.can_redo():
            return None

        self._current_index += 1
        state = self._history[self._current_index]

        logger.debug(f"History redo: {state.display_name}")
        self.state_restored.emit(state)
        self.history_changed.emit()
        return state

    def can_undo(self) -> bool:
        """Можно ли отменить."""
        return self._current_index > 0

    def can_redo(self) -> bool:
        """Можно ли повторить."""
        return self._current_index < len(self._history) - 1

    def get_current(self) -> Optional[HistoryState]:
        """Получить текущее состояние."""
        if 0 <= self._current_index < len(self._history):
            return self._history[self._current_index]
        return None

    def get_history(self) -> List[HistoryState]:
        """Получить всю историю."""
        return self._history.copy()

    def get_undo_stack(self) -> List[HistoryState]:
        """Получить стек для отмены (от новых к старым)."""
        return self._history[: self._current_index][::-1]

    def get_redo_stack(self) -> List[HistoryState]:
        """Получить стек для повтора."""
        return self._history[self._current_index + 1 :]

    def jump_to(self, state_id: str) -> Optional[HistoryState]:
        """Перейти к конкретному состоянию по ID."""
        for i, state in enumerate(self._history):
            if state.id == state_id:
                self._current_index = i
                logger.debug(f"History jump to: {state.display_name}")
                self.state_restored.emit(state)
                self.history_changed.emit()
                return state
        return None

    def clear(self) -> None:
        """Очистить историю."""
        self._history.clear()
        self._current_index = -1
        logger.debug("History cleared")
        self.history_changed.emit()

    @property
    def size(self) -> int:
        """Размер истории."""
        return len(self._history)

    @property
    def current_index(self) -> int:
        """Текущий индекс."""
        return self._current_index
