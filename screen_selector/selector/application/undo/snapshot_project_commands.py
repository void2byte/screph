"""Project commands for persisted subsystems represented by snapshots."""

from __future__ import annotations

from copy import deepcopy

from .project_command import CommandMetadata, ProjectCommand, TransitionDirection
from .snapshot_values import snapshot_values_equal


class SnapshotProjectCommand(ProjectCommand):
    """Apply a before/after payload through a trusted restore callback."""

    def __init__(
        self,
        *,
        before,
        after,
        restore_callback,
        label: str,
        generation: int,
    ) -> None:
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                origin="user",
                estimated_bytes=len(repr(after).encode("utf-8", "replace")),
            )
        )
        self._before = deepcopy(before)
        self._after = deepcopy(after)
        self._restore_callback = restore_callback
        self._skip_first_redo = True

    def _prepare_transition(self, direction: TransitionDirection):
        return None

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            return
        self._restore_callback(
            deepcopy(
                self._after
                if direction is TransitionDirection.REDO
                else self._before
            )
        )

    def _rollback_failed_transition(self, direction, error) -> None:
        del error
        self._restore_callback(deepcopy(
            self._before if direction is TransitionDirection.REDO else self._after
        ))


class SnapshotProjectMutationGateway:
    """Record a completed persisted snapshot transition as one project command."""

    def __init__(self, service, *, restore_callback) -> None:
        self._service = service
        self._restore_callback = restore_callback

    def record_applied(self, before, after, *, label: str):
        if snapshot_values_equal(before, after):
            return False
        command = SnapshotProjectCommand(
            before=before,
            after=after,
            restore_callback=self._restore_callback,
            label=label,
            generation=self._service.project_generation,
        )
        result = self._service.execute(command)
        if not result.ok:
            self._restore_callback(deepcopy(before))
            raise RuntimeError(result.message or "project snapshot command failed")
        return True
