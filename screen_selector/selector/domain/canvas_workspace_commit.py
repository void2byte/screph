"""Immutable final-state envelope for atomic Canvas workspace mutations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceStateSnapshot:
    layout: str
    active_pane_id: str
    pane_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceCommitEnvelope:
    revision: int
    operation: str
    before: CanvasWorkspaceStateSnapshot
    after: CanvasWorkspaceStateSnapshot
    assignments_before: tuple[tuple[str, str], ...] = ()
    assignments_after: tuple[tuple[str, str], ...] = ()
    registered_presentation_ids: tuple[str, ...] = ()
    updated_presentation_ids: tuple[str, ...] = ()
    material_refs: tuple[str, ...] = ()
    rollback_errors: tuple[str, ...] = ()
    rolled_back: bool = False

    @property
    def added_pane_ids(self) -> tuple[str, ...]:
        previous = set(self.before.pane_ids)
        return tuple(item for item in self.after.pane_ids if item not in previous)

    @property
    def removed_pane_ids(self) -> tuple[str, ...]:
        current = set(self.after.pane_ids)
        return tuple(item for item in self.before.pane_ids if item not in current)

    @property
    def changed(self) -> bool:
        return bool(
            self.before != self.after
            or self.assignments_before != self.assignments_after
            or self.registered_presentation_ids
            or self.updated_presentation_ids
            or self.material_refs
            or self.rollback_errors
        )
