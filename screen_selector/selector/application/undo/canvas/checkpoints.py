"""Canvas history: checkpoints."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from ..canvas_project_state import restore_canvas_project_state
from ..project_command import CommandMetadata, ProjectCommand, TransitionDirection
from ..snapshot_values import snapshot_values_equal
from .support import _preparation_canvas, _source_remap_snapshots


def detach_canvas_snapshot(state: dict, reference: dict | None = None) -> dict:
    """Return a detached snapshot that shares unchanged values with ``reference``.

    ``reference`` is an already detached snapshot that nobody mutates: restore
    copies values out and a source remap replaces the whole snapshot. A history
    of document checkpoints therefore keeps one copy of every distinct object
    state instead of two full documents per command.
    """

    if not isinstance(reference, dict):
        return deepcopy(state)
    detached: dict = {}
    for key, value in state.items():
        if key not in reference:
            detached[key] = deepcopy(value)
            continue
        known = reference[key]
        if type(value) is dict and type(known) is dict:
            detached[key] = _share_mapping(value, known)
        elif snapshot_values_equal(known, value):
            detached[key] = known
        else:
            detached[key] = deepcopy(value)
    return detached


def _share_mapping(value: dict, known: dict) -> dict:
    shared: dict = {}
    unchanged = len(value) == len(known)
    for key, item in value.items():
        if key in known and snapshot_values_equal(known[key], item):
            shared[key] = known[key]
        else:
            shared[key] = deepcopy(item)
            unchanged = False
    if unchanged and list(shared) == list(known):
        return known
    return shared


def _owned_values(snapshot: dict, reference: dict) -> list:
    """Values of ``snapshot`` that are not shared with ``reference``."""

    owned = []
    for key, value in snapshot.items():
        known = reference.get(key)
        if value is known:
            continue
        if type(value) is dict and type(known) is dict:
            owned.extend(
                item for item_key, item in value.items()
                if item is not known.get(item_key)
            )
        else:
            owned.append(value)
    return owned


class CanvasProjectSnapshotCommand(ProjectCommand):
    def __init__(
        self,
        controller,
        *,
        before: dict,
        after: dict,
        label: str,
        generation: int,
        already_applied: bool = False,
        share_with: dict | None = None,
    ) -> None:
        # ``share_with`` is the detached after-state of the previous checkpoint
        # command; the new before-state normally equals it value for value.
        detached_before = detach_canvas_snapshot(before, share_with)
        detached_after = detach_canvas_snapshot(after, detached_before)
        owned = _owned_values(detached_after, detached_before)
        if isinstance(share_with, dict):
            owned.extend(_owned_values(detached_before, share_with))
        else:
            owned.append(detached_before)
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                origin="user",
                estimated_bytes=256 + len(repr(owned).encode("utf-8", "replace")),
            )
        )
        self._controller = controller
        self._before = detached_before
        self._after = detached_after
        self._skip_first_redo = bool(already_applied)

    @property
    def detached_after(self) -> dict:
        """Read-only after-state for sharing with the next checkpoint command."""

        return self._after

    def _prepare_source_remap(self, remap_subject):
        def subjects(state):
            return tuple(state.get("elements", {}).values()) + tuple(
                state.get("features", {}).values()
            )
        return _source_remap_snapshots(self, remap_subject, {
            "_before": subjects, "_after": subjects,
        })

    def _prepare_transition(self, direction: TransitionDirection):
        _preparation_canvas(self).stage_snapshot(
            self._after if direction is TransitionDirection.REDO else self._before
        )
        return None

    def _apply_prepared_transition(self, direction, prepared_payload) -> None:
        del prepared_payload
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
            return
        restore_canvas_project_state(
            self._controller,
            self._after if direction is TransitionDirection.REDO else self._before,
        )

    def _rollback_failed_transition(self, direction, error) -> None:
        del error
        restore_canvas_project_state(
            self._controller,
            self._before if direction is TransitionDirection.REDO else self._after,
        )


@dataclass(frozen=True, slots=True)
class CanvasProjectCheckpointBoundary:
    """Opaque pre-mutation state owned by one mutation gateway."""

    owner_token: object
    before: dict[str, object]
