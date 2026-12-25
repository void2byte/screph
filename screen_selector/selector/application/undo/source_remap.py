"""Prepared, signal-free rebasing of authored project history snapshots."""

from __future__ import annotations

from dataclasses import dataclass

from .project_command import TransitionPreparationError


@dataclass(frozen=True)
class CommandSourceRemap:
    command: object
    replacements: tuple[tuple[str, object, object], ...]

    def check_current(self, *, committed: bool = False) -> None:
        for attribute, before, after in self.replacements:
            if getattr(self.command, attribute) is not (after if committed else before):
                raise TransitionPreparationError("Project history snapshot changed during source publication")

    def apply(self, *, rollback: bool = False) -> None:
        for attribute, before, after in self.replacements:
            setattr(self.command, attribute, before if rollback else after)


class SourceRemapPlan:
    """Own replacements until the save owner publishes or abandons its source.

    The caller owns live state and source proof. No Qt signal, stack navigation,
    clean marker or domain callback occurs during commit/rollback.
    """

    def __init__(self, service, signature, changes: tuple[CommandSourceRemap, ...]):
        self._service = service
        self._signature = signature
        self._changes = changes
        self._state = "prepared"

    def check_current(self) -> None:
        if self._state not in {"prepared", "committed"}:
            raise TransitionPreparationError("Source history remap is no longer active")
        self._service._require_source_remap_available()
        if self._service._source_remap_signature() != self._signature:
            raise TransitionPreparationError("Project history changed during source publication")
        for change in self._changes:
            change.check_current(committed=self._state == "committed")

    def commit(self) -> None:
        if self._state != "prepared":
            raise TransitionPreparationError("Source history remap was already completed")
        self.check_current()
        applied = []
        try:
            for change in self._changes:
                applied.append(change)
                change.apply()
        except BaseException:
            for change in reversed(applied):
                change.apply(rollback=True)
            self._state = "rolled_back"
            raise
        self._service._source_remap_epoch += 1
        self._signature = self._service._source_remap_signature()
        self._state = "committed"

    def rollback(self) -> None:
        if self._state == "rolled_back":
            return
        if self._state == "prepared":
            self._state = "rolled_back"
            return
        self.check_current()
        for change in reversed(self._changes):
            change.apply(rollback=True)
        self._service._source_remap_epoch += 1
        self._state = "rolled_back"
