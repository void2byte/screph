"""Application-owned mutation checks; draft stores remain mode-independent."""

from PySide6.QtGui import QUndoStack


class MutationUndoStack(QUndoStack):
    """Retain history while refusing to move its cursor when writes are blocked."""

    def __init__(self, parent, *, can_mutate):
        super().__init__(parent)
        self._can_mutate = can_mutate

    def undo(self):
        if self._can_mutate():
            super().undo()

    def canUndo(self):
        return bool(self._can_mutate() and super().canUndo())

    def canRedo(self):
        return bool(self._can_mutate() and super().canRedo())

    def redo(self):
        if self._can_mutate():
            super().redo()

    def setIndex(self, index):
        if self._can_mutate():
            super().setIndex(index)
