"""Reusable bounded sequence for panel-local immutable snapshots."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from .history_contracts import HistoryEntryView, HistoryText, INITIAL_STATE_TEXT
from .snapshot_values import snapshot_values_equal


@dataclass(frozen=True, slots=True)
class _SnapshotHistoryEntry:
    payload: object
    label_text: HistoryText
    entry_id: str = field(default_factory=lambda: uuid4().hex)
    timestamp: datetime = field(default_factory=datetime.now)
    state_kind: str = "edit"

    @property
    def label(self) -> str:
        return self.label_text.render()


class SnapshotHistoryStore(QObject):
    history_changed = Signal()

    def __init__(
        self,
        initial_payload: object,
        *,
        initial_label: HistoryText = INITIAL_STATE_TEXT,
        max_entries: int = 80,
        parent=None,
    ) -> None:
        super().__init__(parent)
        if not isinstance(initial_label, HistoryText):
            raise TypeError("snapshot initial_label must be HistoryText")
        self._max_entries = max(2, int(max_entries))
        self._entries: list[_SnapshotHistoryEntry] = [
            _SnapshotHistoryEntry(
                payload=deepcopy(initial_payload),
                label_text=initial_label,
                state_kind="initial",
            )
        ]
        self._index = 0

    def entries(self) -> tuple[HistoryEntryView, ...]:
        return tuple(HistoryEntryView(
            entry_id=entry.entry_id, label_text=deepcopy(entry.label_text), index=index,
            timestamp=entry.timestamp, state_kind=entry.state_kind,
        ) for index, entry in enumerate(self._entries))

    def current_entry_id(self) -> str:
        return self._entries[self._index].entry_id

    def current_payload(self):
        return deepcopy(self._entries[self._index].payload)

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._entries) - 1

    def record(
        self,
        payload: object,
        *,
        label: HistoryText,
        state_kind: str = "edit",
    ) -> bool:
        if not isinstance(label, HistoryText):
            raise TypeError("snapshot history label must be HistoryText")
        snapshot = deepcopy(payload)
        if snapshot_values_equal(self._entries[self._index].payload, snapshot):
            return False
        if self.can_redo:
            self._entries = self._entries[: self._index + 1]
        self._entries.append(
            _SnapshotHistoryEntry(
                payload=snapshot,
                label_text=label,
                state_kind=str(state_kind or "edit"),
            )
        )
        overflow = len(self._entries) - self._max_entries
        if overflow > 0:
            self._entries = self._entries[overflow:]
        self._index = len(self._entries) - 1
        self.history_changed.emit()
        return True

    def undo(self):
        if not self.can_undo:
            return None
        return self._move_to_index(self._index - 1)

    def redo(self):
        if not self.can_redo:
            return None
        return self._move_to_index(self._index + 1)

    def move_to(self, entry_id: str):
        target = next(
            (
                index
                for index, entry in enumerate(self._entries)
                if entry.entry_id == str(entry_id)
            ),
            None,
        )
        if target is None:
            return None
        if target == self._index:
            return self.current_payload()
        return self._move_to_index(target)

    def _move_to_index(self, target: int):
        payload = deepcopy(self._entries[target].payload)
        self._index = target
        self.history_changed.emit()
        return payload

    def reset(
        self,
        payload: object,
        *,
        label: HistoryText = INITIAL_STATE_TEXT,
    ) -> None:
        if not isinstance(label, HistoryText):
            raise TypeError("snapshot reset label must be HistoryText")
        self._entries = [
            _SnapshotHistoryEntry(
                payload=deepcopy(payload),
                label_text=label,
                state_kind="initial",
            )
        ]
        self._index = 0
        self.history_changed.emit()
