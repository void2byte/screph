from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from typing import List
from uuid import uuid4

from .models import (
    GraphSpec,
    advance_graph_spec_revision,
    graph_spec_change_flags,
    graph_spec_semantic_digest,
    serialize_graph_spec,
)
from .mutation_service import PreparedGraphMutation, clone_graph_spec
from ..spec_identity import CVSpecRevision


class MethodFlowHistoryRestoreError(RuntimeError):
    """A host failed to restore both the requested graph and its checkpoint."""


@dataclass
class MethodFlowHistoryEntry:
    spec: GraphSpec
    message: str = ""
    entry_id: str = field(default_factory=lambda: uuid4().hex)
    timestamp: datetime = field(default_factory=datetime.now)
    transaction: "MethodFlowTransactionMetadata" = field(
        default_factory=lambda: MethodFlowTransactionMetadata()
    )


@dataclass(frozen=True)
class MethodFlowTransactionMetadata:
    """Audit metadata for one authored graph transition."""

    transaction_id: str = field(default_factory=lambda: uuid4().hex)
    origin: str = "system"
    operation: str = "reset"
    identity_changed: bool = False
    semantic_changed: bool = False
    layout_changed: bool = False
    base_spec_id: str = ""
    result_spec_id: str = ""
    base_revision: CVSpecRevision = field(default_factory=CVSpecRevision)
    result_revision: CVSpecRevision = field(default_factory=CVSpecRevision)
    base_semantic_digest: str = ""
    result_semantic_digest: str = ""

    @property
    def change_kind(self) -> str:
        if self.identity_changed:
            return "identity_replacement"
        if self.semantic_changed and self.layout_changed:
            return "semantic_and_layout"
        if self.semantic_changed:
            return "semantic"
        if self.layout_changed:
            return "layout"
        return "none"

    def to_dict(self) -> dict[str, object]:
        return {
            "transaction_id": self.transaction_id,
            "origin": self.origin,
            "operation": self.operation,
            "change_kind": self.change_kind,
            "identity_changed": self.identity_changed,
            "semantic_changed": self.semantic_changed,
            "layout_changed": self.layout_changed,
            "base_spec_id": self.base_spec_id,
            "result_spec_id": self.result_spec_id,
            "base_revision": self.base_revision.to_dict(),
            "result_revision": self.result_revision.to_dict(),
            "base_semantic_digest": self.base_semantic_digest,
            "result_semantic_digest": self.result_semantic_digest,
        }


@dataclass(frozen=True)
class MethodFlowHistoryEntryView:
    entry_id: str
    message: str
    timestamp: datetime
    transaction: MethodFlowTransactionMetadata


@dataclass(frozen=True)
class MethodFlowHistoryCheckpoint:
    """Opaque rollback point for an observable host commit."""

    entries: tuple[MethodFlowHistoryEntry, ...]
    index: int


def _transaction_label(value: object, *, fallback: str) -> str:
    normalized = str(value or "").strip()
    return normalized or fallback


def _reset_transaction_metadata(
    spec: GraphSpec,
    *,
    origin: str,
    operation: str,
) -> MethodFlowTransactionMetadata:
    semantic_digest = graph_spec_semantic_digest(spec)
    return MethodFlowTransactionMetadata(
        origin=_transaction_label(origin, fallback="system"),
        operation=_transaction_label(operation, fallback="reset"),
        base_spec_id=str(spec.spec_id or ""),
        result_spec_id=str(spec.spec_id or ""),
        base_revision=spec.revision,
        result_revision=spec.revision,
        base_semantic_digest=semantic_digest,
        result_semantic_digest=semantic_digest,
    )


class MethodFlowHistory:
    def __init__(self, *, max_entries: int = 80):
        self._max_entries = max(10, int(max_entries or 80))
        self._entries: List[MethodFlowHistoryEntry] = []
        self._index: int = -1
        self.reset(GraphSpec(), message="Initial state")

    def reset(
        self,
        spec: GraphSpec | None,
        *,
        message: str = "Initial state",
        origin: str = "system",
        operation: str = "reset",
    ) -> None:
        snapshot = clone_graph_spec(spec)
        self._entries = [
            MethodFlowHistoryEntry(
                snapshot,
                str(message or ""),
                transaction=_reset_transaction_metadata(
                    snapshot,
                    origin=origin,
                    operation=operation,
                ),
            )
        ]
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

    def entries(self) -> tuple[MethodFlowHistoryEntryView, ...]:
        return tuple(
            MethodFlowHistoryEntryView(
                entry.entry_id, entry.message, entry.timestamp,
                copy.deepcopy(entry.transaction),
            )
            for entry in self._entries
        )

    def current_entry_id(self) -> str | None:
        if self._index < 0 or self._index >= len(self._entries):
            return None
        return self._entries[self._index].entry_id

    def previous_target(self) -> MethodFlowHistoryEntry | None:
        if not self.can_undo():
            return None
        return copy.deepcopy(self._entries[self._index - 1])

    def next_target(self) -> MethodFlowHistoryEntry | None:
        if not self.can_redo():
            return None
        return copy.deepcopy(self._entries[self._index + 1])

    def target(self, entry_id: str) -> MethodFlowHistoryEntry | None:
        return next(
            (
                copy.deepcopy(entry)
                for entry in self._entries
                if entry.entry_id == str(entry_id)
            ),
            None,
        )

    def activate(
        self,
        entry_id: str,
        *,
        expected_current_entry_id: str | None = None,
    ) -> GraphSpec:
        if (
            expected_current_entry_id is not None
            and self.current_entry_id() != expected_current_entry_id
        ):
            raise RuntimeError("Method-flow history cursor changed.")
        target_index = next(
            (
                index
                for index, entry in enumerate(self._entries)
                if entry.entry_id == str(entry_id)
            ),
            None,
        )
        if target_index is None:
            raise KeyError("Method-flow history entry was not found.")
        return self._move_to_index(target_index)

    def checkpoint(self) -> MethodFlowHistoryCheckpoint:
        return MethodFlowHistoryCheckpoint(
            entries=tuple(copy.deepcopy(self._entries)),
            index=self._index,
        )

    def restore_checkpoint(
        self,
        checkpoint: MethodFlowHistoryCheckpoint,
    ) -> None:
        if not isinstance(checkpoint, MethodFlowHistoryCheckpoint):
            raise TypeError("Invalid method-flow history checkpoint.")
        entries = list(copy.deepcopy(checkpoint.entries))
        index = int(checkpoint.index)
        if not entries or index < 0 or index >= len(entries):
            raise ValueError("Invalid method-flow history checkpoint state.")
        self._entries = entries
        self._index = index

    def synchronize_current_snapshot(self, spec: GraphSpec) -> None:
        """Refresh the current cursor snapshot after guarded undo/redo restore."""

        if self._index < 0 or self._index >= len(self._entries):
            raise RuntimeError("Method-flow history has no current entry.")
        current = self._entries[self._index].spec
        synchronized = clone_graph_spec(spec)
        if str(current.spec_id or "") != str(synchronized.spec_id or ""):
            raise ValueError(
                "Cannot synchronize history cursor across graph identities."
            )
        semantic_changed, layout_changed = graph_spec_change_flags(
            current,
            synchronized,
        )
        if semantic_changed or layout_changed:
            raise ValueError(
                "Cannot synchronize history cursor with different authored "
                "graph content."
            )
        if (
            synchronized.revision.semantic < current.revision.semantic
            or synchronized.revision.layout < current.revision.layout
        ):
            raise ValueError(
                "Cannot rewind graph revision while synchronizing history."
            )
        self._entries[self._index].spec = synchronized

    def record(
        self,
        spec: GraphSpec | None,
        *,
        message: str = "",
        origin: str = "ui",
        operation: str = "",
        transaction_id: str = "",
        advance_revision: bool = True,
    ) -> bool:
        authored = spec or GraphSpec()
        transaction = None
        if 0 <= self._index < len(self._entries):
            current = self._entries[self._index].spec
            base_spec_id = str(current.spec_id or "")
            result_spec_id = str(authored.spec_id or "")
            identity_changed = base_spec_id != result_spec_id
            base_revision = current.revision
            base_semantic_digest = graph_spec_semantic_digest(current)
            if advance_revision and not identity_changed:
                semantic_changed, layout_changed = advance_graph_spec_revision(
                    current,
                    authored,
                    base_revision=authored.revision,
                )
            else:
                semantic_changed, layout_changed = graph_spec_change_flags(
                    current,
                    authored,
                )
                if (
                    not identity_changed
                    and semantic_changed
                    and authored.revision.semantic <= base_revision.semantic
                ):
                    raise ValueError(
                        "Prepared semantic graph transition did not advance "
                        "the semantic revision."
                    )
                if (
                    not identity_changed
                    and layout_changed
                    and authored.revision.layout <= base_revision.layout
                ):
                    raise ValueError(
                        "Prepared layout graph transition did not advance "
                        "the layout revision."
                    )
            if (
                not identity_changed
                and not semantic_changed
                and not layout_changed
            ):
                if message:
                    self._entries[self._index].message = str(message)
                return False
            transaction = MethodFlowTransactionMetadata(
                transaction_id=_transaction_label(
                    transaction_id,
                    fallback=uuid4().hex,
                ),
                origin=_transaction_label(origin, fallback="ui"),
                operation=_transaction_label(
                    operation,
                    fallback=str(message or "").strip() or "graph_mutation",
                ),
                identity_changed=identity_changed,
                semantic_changed=semantic_changed,
                layout_changed=layout_changed,
                base_spec_id=base_spec_id,
                result_spec_id=result_spec_id,
                base_revision=base_revision,
                result_revision=authored.revision,
                base_semantic_digest=base_semantic_digest,
                result_semantic_digest=graph_spec_semantic_digest(authored),
            )
        snapshot = clone_graph_spec(authored)
        if transaction is None:
            transaction = _reset_transaction_metadata(
                snapshot,
                origin=origin,
                operation=operation or message or "record",
            )
        if self.can_redo():
            self._entries = self._entries[: self._index + 1]
        self._entries.append(
            MethodFlowHistoryEntry(
                snapshot,
                str(message or ""),
                transaction=transaction,
            )
        )
        if len(self._entries) > self._max_entries:
            overflow = len(self._entries) - self._max_entries
            self._entries = self._entries[overflow:]
            self._index = max(self._index - overflow, 0)
        self._index = len(self._entries) - 1
        return True

    def append_prepared(
        self,
        prepared: PreparedGraphMutation,
        *,
        message: str = "",
    ) -> bool:
        """Append an exact service-prepared transition without re-owning it."""

        if not isinstance(prepared, PreparedGraphMutation):
            raise TypeError("History requires PreparedGraphMutation.")
        if not prepared.changed:
            return False
        if self._index < 0 or self._index >= len(self._entries):
            raise RuntimeError("Method-flow history has no current entry.")
        current = self._entries[self._index].spec
        if serialize_graph_spec(current) != serialize_graph_spec(
            prepared.base_spec
        ):
            raise ValueError(
                "Prepared graph transition base does not match history cursor."
            )

        request = prepared.request
        transaction = MethodFlowTransactionMetadata(
            transaction_id=request.transaction_id,
            origin=request.origin,
            operation=request.operation,
            identity_changed=prepared.identity_changed,
            semantic_changed=prepared.semantic_changed,
            layout_changed=prepared.layout_changed,
            base_spec_id=str(prepared.base_spec.spec_id or ""),
            result_spec_id=str(prepared.result_spec.spec_id or ""),
            base_revision=prepared.base_spec.revision,
            result_revision=prepared.result_spec.revision,
            base_semantic_digest=graph_spec_semantic_digest(
                prepared.base_spec
            ),
            result_semantic_digest=graph_spec_semantic_digest(
                prepared.result_spec
            ),
        )
        entry = MethodFlowHistoryEntry(
            clone_graph_spec(prepared.result_spec),
            str(message or ""),
            transaction=transaction,
        )
        if self.can_redo():
            self._entries = self._entries[: self._index + 1]
        self._entries.append(entry)
        if len(self._entries) > self._max_entries:
            overflow = len(self._entries) - self._max_entries
            self._entries = self._entries[overflow:]
            self._index = max(self._index - overflow, 0)
        self._index = len(self._entries) - 1
        return True

    def undo(self) -> GraphSpec | None:
        if not self.can_undo():
            return None
        return self._move_to_index(self._index - 1)

    def redo(self) -> GraphSpec | None:
        if not self.can_redo():
            return None
        return self._move_to_index(self._index + 1)

    def move_to(self, entry_id: str) -> GraphSpec | None:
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
        return self._move_to_index(target)

    def _move_to_index(self, target: int) -> GraphSpec:
        snapshot = clone_graph_spec(self._entries[target].spec)
        self._index = target
        return snapshot
