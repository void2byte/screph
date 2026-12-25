"""Project-history command for bounded temporal-track deltas.

The command stores only tracks touched by one canonical mutation.  The
temporal sidecar remains the persistence authority while ``ProjectUndoService``
remains the only history authority.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Callable

from screen_selector.selector.domain.temporal_markup import TemporalTrack

from .project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationContext,
)


@dataclass(frozen=True, slots=True)
class TemporalTrackDeltaRow:
    track_id: str
    before: TemporalTrack | None
    after: TemporalTrack | None

    def __post_init__(self) -> None:
        track_id = str(self.track_id or "").strip()
        if not track_id:
            raise ValueError("Temporal delta track_id is required.")
        for value in (self.before, self.after):
            if value is not None and not isinstance(value, TemporalTrack):
                raise TypeError("Temporal delta values must be TemporalTrack or None.")
            if value is not None and value.track_id != track_id:
                raise ValueError("Temporal delta value has another track identity.")
        if self.before == self.after:
            raise ValueError("Temporal delta row must change its track.")
        object.__setattr__(self, "track_id", track_id)


@dataclass(frozen=True, slots=True)
class TemporalTrackDelta:
    rows: tuple[TemporalTrackDeltaRow, ...]

    def __post_init__(self) -> None:
        rows = tuple(self.rows or ())
        if not rows:
            raise ValueError("Temporal track delta must not be empty.")
        if any(not isinstance(item, TemporalTrackDeltaRow) for item in rows):
            raise TypeError("Temporal track delta contains an invalid row.")
        if len({item.track_id for item in rows}) != len(rows):
            raise ValueError("Temporal track delta contains duplicate track ids.")
        object.__setattr__(self, "rows", rows)

    @property
    def track_ids(self) -> tuple[str, ...]:
        return tuple(item.track_id for item in self.rows)

    @property
    def observation_count(self) -> int:
        return sum(
            len(value.observations)
            for item in self.rows
            for value in (item.before, item.after)
            if value is not None
        )

    @property
    def estimated_bytes(self) -> int:
        payload = [
            {
                "track_id": item.track_id,
                "before": item.before.to_dict() if item.before is not None else None,
                "after": item.after.to_dict() if item.after is not None else None,
            }
            for item in self.rows
        ]
        return len(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        )


class TemporalTrackDeltaProjectCommand(ProjectCommand):
    """Navigate one already-applied temporal delta on the global stack."""

    def __init__(
        self,
        *,
        delta: TemporalTrackDelta,
        prepare_callback: Callable[
            [TemporalTrackDelta, TransitionDirection, bool, TransitionPreparationContext], None
        ],
        apply_callback: Callable[
            [TemporalTrackDelta, TransitionDirection, bool], None
        ],
        label: str,
        generation: int,
    ) -> None:
        if not isinstance(delta, TemporalTrackDelta):
            raise TypeError("Temporal history command requires a typed delta.")
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                origin="user",
                affected_subjects=tuple(
                    SubjectRef("temporal_track", track_id)
                    for track_id in delta.track_ids
                ),
                estimated_bytes=delta.estimated_bytes,
            )
        )
        self.delta = delta
        self.observation_count = delta.observation_count
        self._prepare_callback = prepare_callback
        self._apply_callback = apply_callback
        self._skip_first_redo = True

    def _prepare_transition(self, direction: TransitionDirection):
        initial_redo = (
            direction is TransitionDirection.REDO and self._skip_first_redo
        )
        self._prepare_callback(self.delta, direction, initial_redo, self.preparation_context)
        return initial_redo

    def _apply_prepared_transition(
        self,
        direction: TransitionDirection,
        prepared_payload,
    ) -> None:
        if bool(prepared_payload):
            self._skip_first_redo = False
            return
        self._apply_callback(self.delta, direction, False)

    def _rollback_failed_transition(
        self,
        direction: TransitionDirection,
        error: BaseException,
    ) -> None:
        del error
        inverse = (
            TransitionDirection.REDO
            if direction is TransitionDirection.UNDO
            else TransitionDirection.UNDO
        )
        self._apply_callback(self.delta, inverse, True)


__all__ = [
    "TemporalTrackDelta",
    "TemporalTrackDeltaProjectCommand",
    "TemporalTrackDeltaRow",
]
