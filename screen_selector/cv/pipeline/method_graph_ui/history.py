from __future__ import annotations

from dataclasses import dataclass
from typing import List

from .models import GraphSpec, deserialize_graph_spec, serialize_graph_spec


def clone_graph_spec(spec: GraphSpec | None) -> GraphSpec:
    return deserialize_graph_spec(serialize_graph_spec(spec or GraphSpec()))


@dataclass
class MethodFlowHistoryEntry:
    spec: GraphSpec
    message: str = ""


class MethodFlowHistory:
    def __init__(self, *, max_entries: int = 80):
        self._max_entries = max(10, int(max_entries or 80))
        self._entries: List[MethodFlowHistoryEntry] = []
        self._index: int = -1
        self.reset(GraphSpec(), message="Initial state")

    def reset(self, spec: GraphSpec | None, *, message: str = "Initial state") -> None:
        self._entries = [MethodFlowHistoryEntry(clone_graph_spec(spec), str(message or ""))]
        self._index = 0

    def can_undo(self) -> bool:
        return self._index > 0

    def can_redo(self) -> bool:
        return 0 <= self._index < (len(self._entries) - 1)

    def undo_label(self) -> str:
        if not self.can_undo():
            return ""
        return str(self._entries[self._index - 1].message or "")

    def redo_label(self) -> str:
        if not self.can_redo():
            return ""
        return str(self._entries[self._index + 1].message or "")

    def current(self) -> GraphSpec:
        if self._index < 0 or self._index >= len(self._entries):
            return GraphSpec()
        return clone_graph_spec(self._entries[self._index].spec)

    def record(self, spec: GraphSpec | None, *, message: str = "") -> bool:
        snapshot = clone_graph_spec(spec)
        serialized = serialize_graph_spec(snapshot)
        if 0 <= self._index < len(self._entries):
            current_serialized = serialize_graph_spec(self._entries[self._index].spec)
            if current_serialized == serialized:
                if message:
                    self._entries[self._index].message = str(message)
                return False
        if self.can_redo():
            self._entries = self._entries[: self._index + 1]
        self._entries.append(MethodFlowHistoryEntry(snapshot, str(message or "")))
        if len(self._entries) > self._max_entries:
            overflow = len(self._entries) - self._max_entries
            self._entries = self._entries[overflow:]
            self._index = max(self._index - overflow, 0)
        self._index = len(self._entries) - 1
        return True

    def undo(self) -> GraphSpec | None:
        if not self.can_undo():
            return None
        self._index -= 1
        return clone_graph_spec(self._entries[self._index].spec)

    def redo(self) -> GraphSpec | None:
        if not self.can_redo():
            return None
        self._index += 1
        return clone_graph_spec(self._entries[self._index].spec)
