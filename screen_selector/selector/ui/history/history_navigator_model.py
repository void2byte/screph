"""Qt model of the currently routed project or local history."""

from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt

from screen_selector.selector.application.undo.undo_context_registry import (
    UndoContextRegistry,
)
from screen_selector.selector.application.undo.undo_router import UndoRouter


class HistoryNavigatorModel(QAbstractListModel):
    EntryIdRole = int(Qt.ItemDataRole.UserRole) + 1
    EntryIndexRole = int(Qt.ItemDataRole.UserRole) + 2
    StateKindRole = int(Qt.ItemDataRole.UserRole) + 3
    StaleReasonRole = int(Qt.ItemDataRole.UserRole) + 4
    AuthorsRole = int(Qt.ItemDataRole.UserRole) + 5

    def __init__(
        self,
        registry: UndoContextRegistry,
        router: UndoRouter,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._registry = registry
        self._router = router
        self._entries = ()
        registry.active_context_changed.connect(self.refresh)
        registry.active_history_changed.connect(self.refresh)
        self.refresh()

    @property
    def context_label(self) -> str:
        adapter = self._registry.active_adapter
        return "" if adapter is None else adapter.context_label

    @property
    def current_entry_id(self) -> str | None:
        adapter = self._registry.active_adapter
        return None if adapter is None else adapter.current_entry_id()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._entries):
            return None
        entry = self._entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.label
        if role == Qt.ItemDataRole.ToolTipRole:
            details = [entry.impact_summary, entry.stale_reason]
            details = [detail for detail in details if detail]
            return "\n".join(details) or entry.label
        if role == Qt.ItemDataRole.CheckStateRole:
            return (
                Qt.CheckState.Checked
                if entry.entry_id == self.current_entry_id
                else Qt.CheckState.Unchecked
            )
        if role == self.EntryIdRole:
            return entry.entry_id
        if role == self.EntryIndexRole:
            return entry.index
        if role == self.StateKindRole:
            return entry.state_kind
        if role == self.StaleReasonRole:
            return entry.stale_reason
        if role == self.AuthorsRole:
            return entry.authors
        return None

    def roleNames(self):
        roles = super().roleNames()
        roles[self.EntryIdRole] = b"entryId"
        roles[self.EntryIndexRole] = b"entryIndex"
        roles[self.StateKindRole] = b"stateKind"
        roles[self.StaleReasonRole] = b"staleReason"
        roles[self.AuthorsRole] = b"authors"
        return roles

    def authors(self) -> tuple:
        """Everybody whose changes are in the history, in the order of their first one."""
        return tuple(dict.fromkeys(author for entry in self._entries for author in entry.authors))

    def move_to_row(self, row: int):
        if not 0 <= int(row) < len(self._entries):
            return None
        entry = self._entries[int(row)]
        adapter = self._registry.active_adapter
        if adapter is None:
            return None
        return self._router.move_to(entry.entry_id, key=adapter.key)

    def refresh(self, *_args) -> None:
        adapter = self._registry.active_adapter
        entries = () if adapter is None else tuple(adapter.entries())
        self.beginResetModel()
        self._entries = entries
        self.endResetModel()

