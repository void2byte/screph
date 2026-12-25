"""Adapter from Capture-owned temporal identity to SequenceContext."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Mapping

from ..contracts import SequenceContext, SequenceScope


@dataclass(frozen=True, slots=True)
class SequenceCaptureInputIdentity:
    """Transient acquisition identity; the playhead is deliberately separate."""

    project_ref: str
    project_revision: int
    timeline_id: str
    timeline_revision: int
    source_generation: int
    source_frame_count: int
    start_frame: int
    end_frame: int


class CaptureSequenceContextAdapter:
    """Reads only public Capture/project ports and freezes ranges on command."""

    def __init__(
        self,
        *,
        project_ref: Callable[[], str],
        project_revision: Callable[[], int],
        timeline_state: Callable[[], Mapping[str, Any] | None],
        frame_count: Callable[[], int],
        current_frame: Callable[[], int],
        freeze_range: Callable[[int, int], object],
    ) -> None:
        self._project_ref = project_ref
        self._project_revision = project_revision
        self._timeline_state = timeline_state
        self._frame_count = frame_count
        self._current_frame = current_frame
        self._freeze_range = freeze_range
        self._context_revision = 0
        self._last_identity: tuple[object, ...] | None = None
        self._last_context: SequenceContext | None = None
        self._last_metadata: tuple[object, ...] | None = None

    def read_context(
        self,
        scope: SequenceScope | None = None,
    ) -> SequenceContext:
        metadata, current = self._read_stable_metadata()
        (project_ref, project_revision, timeline_id, timeline_revision,
         source_generation, count) = metadata
        effective_scope = self._normalize_scope(scope, count, current)
        identity = (*metadata, effective_scope)
        if identity != self._last_identity:
            self._context_revision += 1
            self._last_identity = identity
        context = SequenceContext(
            project_ref=project_ref,
            project_revision=project_revision,
            timeline_id=timeline_id,
            timeline_revision=timeline_revision,
            source_frame_count=count,
            scope=effective_scope,
            context_revision=self._context_revision,
        )
        self._last_context = context
        self._last_metadata = metadata
        return context

    def input_identity(self, context: SequenceContext) -> SequenceCaptureInputIdentity:
        """Validate a published context against fresh Capture/project metadata."""

        metadata, _current = self._read_stable_metadata()
        if (
            self._last_context != context
            or self._last_metadata != metadata
            or context.scope is None
        ):
            raise RuntimeError("sequence_authoring_context_stale: Capture/project changed.")
        return SequenceCaptureInputIdentity(
            *metadata, context.scope.start_frame, context.scope.end_frame
        )

    def input_is_current(self, identity: SequenceCaptureInputIdentity) -> bool:
        """Check an acquisition independently of subsequent playhead changes."""

        metadata, _current = self._read_stable_metadata()
        return metadata == (
            identity.project_ref, identity.project_revision, identity.timeline_id,
            identity.timeline_revision, identity.source_generation,
            identity.source_frame_count,
        )

    def _read_stable_metadata(self) -> tuple[tuple[object, ...], int]:
        before, _current = self._read_metadata()
        after, current = self._read_metadata()
        if before != after:
            raise RuntimeError("sequence_capture_context_unstable: metadata changed while reading.")
        return after, current

    def _read_metadata(self) -> tuple[tuple[object, ...], int]:
        # revision_snapshot is metadata-only and works for both RAM and external
        # sources. Never acquire a throwaway frozen input to discover identity.
        state = dict(self._timeline_state() or {})
        generation = state.get("source_generation")
        if type(generation) is not int or generation < 0:
            raise RuntimeError("sequence_capture_generation_unavailable: Capture metadata required.")
        count_value = (
            state.get("frame_count")
            if "frame_count" in state
            else self._frame_count()
        )
        current_value = (
            state.get("current_frame")
            if "current_frame" in state
            else self._current_frame()
        )
        count = max(0, int(count_value or 0))
        current = int(current_value or 0)
        current = min(max(0, current), max(0, count - 1))

        timeline_id = str(state.get("timeline_id") or "")
        timeline_revision = int(state.get("timeline_revision") or 0)
        if count and not timeline_id:
            raise RuntimeError("sequence_timeline_context_unavailable: Capture metadata required.")
        project_ref = str(self._project_ref() or "runtime-project:unbound")
        project_revision = max(0, int(self._project_revision()))
        identity = (
            project_ref,
            project_revision,
            timeline_id,
            timeline_revision,
            generation,
            count,
        )
        return identity, current

    def freeze_scope(self, scope: SequenceScope) -> object:
        return self._freeze_range(scope.start_frame, scope.end_frame)

    @staticmethod
    def _normalize_scope(
        scope: SequenceScope | None,
        frame_count: int,
        current_frame: int,
    ) -> SequenceScope | None:
        if frame_count <= 0:
            return None
        if scope is None:
            return SequenceScope(0, frame_count - 1, current_frame)
        start = min(scope.start_frame, frame_count - 1)
        end = min(max(start, scope.end_frame), frame_count - 1)
        anchor = min(max(start, scope.anchor_frame), end)
        return SequenceScope(start, end, anchor)
