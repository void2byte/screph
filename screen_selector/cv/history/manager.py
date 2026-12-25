"""
Processing history with Undo/Redo support.

Contains classes for storing the history of processing results
and navigating it.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Any, Optional
from uuid import uuid4
import numpy as np

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap, QImage

from ..utils import get_logger
from screen_selector.shared.selection_context import SelectionContextToken

logger = get_logger(__name__)


@dataclass
class HistoryState:
    """A processing history state."""

    id: str = field(default_factory=lambda: str(uuid4())[:8])
    timestamp: datetime = field(default_factory=datetime.now)
    mode: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    mask: Optional[np.ndarray] = None
    contours: Optional[List[np.ndarray]] = None
    metrics: Dict[str, Any] = field(default_factory=dict)
    thumbnail: Optional[QPixmap] = None
    description: str = ""
    selection_element_id: str = ""
    roi_rect: Optional[tuple[float, float, float, float]] = None
    roi_image: Optional[np.ndarray] = None
    preview_image: Optional[QImage] = None
    pipeline_spec: Dict[str, Any] = field(default_factory=dict)
    graph_spec: Dict[str, Any] = field(default_factory=dict)
    pipeline_runtime_mode: str = ""
    pipeline_step_previews: List[Dict[str, Any]] = field(default_factory=list)
    pipeline_frame: Any = None
    result_frame: Any = None
    detections: Any = None
    elements: Any = None
    values: Any = None
    text: Any = None
    context_token: Dict[str, Any] = field(default_factory=dict)
    input_provenance: Dict[str, Any] = field(default_factory=dict)
    roi_shape_mask: Optional[np.ndarray] = None
    execution_recipe: Dict[str, Any] = field(default_factory=dict)
    execution_recipe_hash: str = ""
    result_publication: Any = None

    @property
    def selection_context(self) -> SelectionContextToken:
        token = SelectionContextToken.from_value(self.context_token)
        if token.element_id or not self.selection_element_id:
            return token
        return SelectionContextToken(element_id=str(self.selection_element_id or ""))

    @property
    def display_name(self) -> str:
        """Display name for the UI."""
        time_str = self.timestamp.strftime("%H:%M:%S")
        return f"[{time_str}] {self.mode}"

    @property
    def short_name(self) -> str:
        """Short name."""
        return self.mode or "Unknown"

    def create_thumbnail(self, preview: QImage, size: int = 48) -> None:
        """Create a thumbnail from the preview."""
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
    History manager with Undo/Redo support.

    Signals:
        history_changed: The history changed
        state_restored: A state was restored (HistoryState)
    """

    history_changed = Signal()
    state_restored = Signal(object)  # HistoryState

    def __init__(self, max_size: int = 20, parent=None):
        super().__init__(parent)
        self._history: List[HistoryState] = []
        self._current_index: int = -1
        self._max_size = max_size
        self._active_selection_element_id = ""
        self._active_context = SelectionContextToken()

    def push(self, state: HistoryState) -> None:
        """
        Add a state to the history.

        When adding after an undo, removes the entire redo history.
        """
        # Remove only the active ROI's redo branch. Histories belonging to
        # other canvas elements remain independent and must not disappear when
        # this ROI is processed again.
        if self._current_index < len(self._history) - 1:
            selection_context = state.selection_context
            self._history = [
                item
                for index, item in enumerate(self._history)
                if index <= self._current_index
                or item.selection_context != selection_context
            ]

        # Add a new state
        self._history.append(state)
        self._current_index = len(self._history) - 1
        self._active_selection_element_id = str(state.selection_element_id or "")
        self._active_context = state.selection_context

        # Limit the size
        while len(self._history) > self._max_size:
            self._history.pop(0)
            self._current_index -= 1

        logger.debug(f"History push: {state.display_name}, total={len(self._history)}")
        self.history_changed.emit()

    def undo(self) -> Optional[HistoryState]:
        """Undo the last action."""
        if not self.can_undo():
            return None

        self._current_index = self._matching_index_before(self._current_index)
        state = self._history[self._current_index]

        logger.debug(f"History undo: {state.display_name}")
        self.state_restored.emit(state)
        self.history_changed.emit()
        return state

    def redo(self) -> Optional[HistoryState]:
        """Redo the undone action."""
        if not self.can_redo():
            return None

        self._current_index = self._matching_index_after(self._current_index)
        state = self._history[self._current_index]

        logger.debug(f"History redo: {state.display_name}")
        self.state_restored.emit(state)
        self.history_changed.emit()
        return state

    def can_undo(self) -> bool:
        """Whether undo is possible."""
        return self._matching_index_before(self._current_index) >= 0

    def can_redo(self) -> bool:
        """Whether redo is possible."""
        return self._matching_index_after(self._current_index) >= 0

    def get_current(self) -> Optional[HistoryState]:
        """Get the current state."""
        if 0 <= self._current_index < len(self._history):
            return self._history[self._current_index]
        return None

    def get_history(self) -> List[HistoryState]:
        """Get the entire history."""
        return self._history.copy()

    @property
    def active_context(self) -> SelectionContextToken:
        """Immutable identity currently used by filtered navigation."""

        return self._active_context

    def get_undo_stack(self) -> List[HistoryState]:
        """Get the undo stack (from newest to oldest)."""
        return [
            state
            for state in self._history[: self._current_index][::-1]
            if self._matches_active_selection(state)
        ]

    def get_redo_stack(self) -> List[HistoryState]:
        """Get the redo stack."""
        return [
            state
            for state in self._history[self._current_index + 1 :]
            if self._matches_active_selection(state)
        ]

    def jump_to(self, state_id: str) -> Optional[HistoryState]:
        """Go to a specific state by ID."""
        for i, state in enumerate(self._history):
            if state.id == state_id:
                self._current_index = i
                self._active_selection_element_id = str(
                    state.selection_element_id or ""
                )
                self._active_context = state.selection_context
                logger.debug(f"History jump to: {state.display_name}")
                self.state_restored.emit(state)
                self.history_changed.emit()
                return state
        return None

    def restore_latest_for_selection(self, element_id: str) -> Optional[HistoryState]:
        selection_id = str(element_id or "")
        self._active_selection_element_id = selection_id
        for index in range(len(self._history) - 1, -1, -1):
            state = self._history[index]
            if str(state.selection_element_id or "") != selection_id:
                continue
            self._current_index = index
            self.state_restored.emit(state)
            self.history_changed.emit()
            return state
        self.history_changed.emit()
        return None

    def restore_latest_for_context(self, context: object) -> Optional[HistoryState]:
        token = SelectionContextToken.from_value(context)
        self._active_selection_element_id = token.element_id
        self._active_context = token
        for index in range(len(self._history) - 1, -1, -1):
            state = self._history[index]
            if state.selection_context != token:
                continue
            self._current_index = index
            self.state_restored.emit(state)
            self.history_changed.emit()
            return state
        self.history_changed.emit()
        return None

    def restore_latest_stale_for_context(
        self,
        context: object,
    ) -> tuple[Optional[HistoryState], str]:
        token = SelectionContextToken.from_value(context)
        self._active_selection_element_id = token.element_id
        self._active_context = token
        for index in range(len(self._history) - 1, -1, -1):
            state = self._history[index]
            state_token = state.selection_context
            if state_token.subject_key != token.subject_key:
                continue
            reason = state_token.stale_reason_against(token)
            if not reason:
                continue
            self._current_index = index
            self.state_restored.emit(state)
            self.history_changed.emit()
            return state, reason
        self.history_changed.emit()
        return None, ""

    def set_active_selection(self, element_id: str) -> None:
        self._active_selection_element_id = str(element_id or "")
        self._active_context = SelectionContextToken(element_id=str(element_id or ""))
        self.history_changed.emit()

    def set_active_context(self, context: object) -> None:
        self._active_context = SelectionContextToken.from_value(context)
        self._active_selection_element_id = self._active_context.element_id
        self.history_changed.emit()

    def discard_selection(self, element_id: str) -> int:
        """Remove all runtime history owned by a deleted canvas element."""
        selection_id = str(element_id or "")
        if not selection_id:
            return 0
        current_state_id = (
            self._history[self._current_index].id
            if 0 <= self._current_index < len(self._history)
            else ""
        )
        previous_size = len(self._history)
        self._history = [
            state
            for state in self._history
            if str(state.selection_element_id or "") != selection_id
        ]
        removed = previous_size - len(self._history)
        if not removed:
            return 0
        if self._active_selection_element_id == selection_id:
            self._active_selection_element_id = ""
            self._active_context = SelectionContextToken()
            self._current_index = min(self._current_index, len(self._history) - 1)
        else:
            self._current_index = next(
                (
                    index
                    for index, state in enumerate(self._history)
                    if state.id == current_state_id
                ),
                min(self._current_index, len(self._history) - 1),
            )
        logger.info(
            "Discarded CV runtime history for deleted element id=%s states=%s",
            selection_id,
            removed,
        )
        self.history_changed.emit()
        return removed

    def _matches_active_selection(self, state: HistoryState) -> bool:
        if self._active_context.project_ref or self._active_context.source_revision:
            return state.selection_context == self._active_context
        return str(state.selection_element_id or "") == self._active_selection_element_id

    def _matching_index_before(self, index: int) -> int:
        for candidate in range(index - 1, -1, -1):
            if self._matches_active_selection(self._history[candidate]):
                return candidate
        return -1

    def _matching_index_after(self, index: int) -> int:
        for candidate in range(index + 1, len(self._history)):
            if self._matches_active_selection(self._history[candidate]):
                return candidate
        return -1

    def clear(self) -> None:
        """Clear the history."""
        self._history.clear()
        self._current_index = -1
        self._active_selection_element_id = ""
        self._active_context = SelectionContextToken()
        logger.debug("History cleared")
        self.history_changed.emit()

    @property
    def size(self) -> int:
        """History size."""
        return len(self._history)

    @property
    def current_index(self) -> int:
        """Current index."""
        return self._current_index
