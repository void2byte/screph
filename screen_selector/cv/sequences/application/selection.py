"""Qt-free linked selection coordinator for the Sequence workspace."""

from __future__ import annotations

from dataclasses import replace

from ..contracts import (
    SequenceContext,
    SequenceInputRef,
    SequenceObservationProjection,
    SequenceSelection,
)


class SequenceSelectionCoordinator:
    """Own one context-bound selection shared by all presentation surfaces.

    Widgets submit semantic focus changes here and render the returned immutable
    snapshot. Repeating the same selection is a no-op, which prevents feedback
    loops when Timeline/Canvas/inventory mirror one another.
    """

    def __init__(self) -> None:
        self._selection: SequenceSelection | None = None
        self._context_identity: tuple[object, ...] | None = None

    @property
    def selection(self) -> SequenceSelection | None:
        return self._selection

    def unbind_context(self) -> None:
        """Drop all transient focus before an authoritative context switch."""

        self._selection = None
        self._context_identity = None

    def bind_context(
        self,
        context: SequenceContext,
        *,
        run_id: str = "",
        input_ref: SequenceInputRef | None = None,
    ) -> SequenceSelection:
        """Bind to authoritative Capture context and preserve only valid focus."""

        self._require_context(context)
        identity = self._identity(context)
        anchor = (
            context.scope.anchor_frame
            if context.scope is not None
            else -1
        )
        previous = self._selection
        preserve_focus = bool(
            previous is not None
            and self._context_identity == identity
            and previous.run_id == str(run_id or "")
            and previous.timeline_frame_index == anchor
        )
        self._context_identity = identity
        if previous is None:
            self._selection = SequenceSelection(
                context_digest=context.digest,
                revision=0,
                run_id=str(run_id or ""),
                timeline_frame_index=anchor,
                input_ref=input_ref,
            )
            return self._selection
        return self._update(
            context_digest=context.digest,
            run_id=str(run_id or ""),
            timeline_frame_index=anchor,
            sequence_number=(
                previous.sequence_number if preserve_focus else -1
            ),
            observation_ref=(
                previous.observation_ref if preserve_focus else ""
            ),
            output_kind=previous.output_kind if preserve_focus else "",
            entity_ref=previous.entity_ref if preserve_focus else "",
            issue_code=previous.issue_code if preserve_focus else "",
            input_ref=input_ref,
        )

    def select_run(
        self,
        context: SequenceContext,
        run_id: str,
    ) -> SequenceSelection:
        self._require_bound_context(context)
        anchor = (
            context.scope.anchor_frame
            if context.scope is not None
            else -1
        )
        return self._update(
            run_id=str(run_id or ""),
            timeline_frame_index=anchor,
            sequence_number=-1,
            observation_ref="",
            output_kind="",
            entity_ref="",
            issue_code="",
        )

    def select_timeline_frame(
        self,
        context: SequenceContext,
        frame_index: int,
        *,
        input_ref: SequenceInputRef | None = None,
    ) -> SequenceSelection:
        self._require_bound_context(context)
        frame = int(frame_index)
        if context.scope is None or not (
            context.scope.start_frame <= frame <= context.scope.end_frame
        ):
            raise ValueError(
                "Selected timeline frame is outside the active Sequence scope."
            )
        current = self._require_selection()
        preserve_focus = current.timeline_frame_index == frame
        return self._update(
            timeline_frame_index=frame,
            sequence_number=(
                current.sequence_number if preserve_focus else -1
            ),
            observation_ref=(
                current.observation_ref if preserve_focus else ""
            ),
            output_kind=current.output_kind if preserve_focus else "",
            entity_ref=current.entity_ref if preserve_focus else "",
            issue_code=current.issue_code if preserve_focus else "",
            input_ref=input_ref,
        )

    def select_observation(
        self,
        context: SequenceContext,
        *,
        run_id: str,
        timeline_frame_index: int,
        observation: SequenceObservationProjection,
    ) -> SequenceSelection:
        self._require_bound_context(context)
        if not isinstance(observation, SequenceObservationProjection):
            raise TypeError(
                "observation must be a SequenceObservationProjection."
            )
        current = self._require_selection()
        if not run_id or run_id != current.run_id:
            raise LookupError(
                "Observation belongs to another or unselected Sequence run."
            )
        frame = int(timeline_frame_index)
        if context.scope is None or not (
            context.scope.start_frame <= frame <= context.scope.end_frame
        ):
            raise ValueError(
                "Observation frame is outside the active Sequence scope."
            )
        return self._update(
            timeline_frame_index=frame,
            sequence_number=observation.sequence_number,
            observation_ref=observation.observation_ref,
            output_kind=observation.output_kind,
            entity_ref=observation.entity_ref,
            issue_code="",
        )

    def select_issue(
        self,
        context: SequenceContext,
        *,
        run_id: str,
        timeline_frame_index: int,
        sequence_number: int,
        issue_code: str,
    ) -> SequenceSelection:
        self._require_bound_context(context)
        current = self._require_selection()
        if not issue_code:
            raise ValueError("issue_code must not be empty.")
        if not run_id or run_id != current.run_id:
            raise LookupError(
                "Issue belongs to another or unselected Sequence run."
            )
        frame = int(timeline_frame_index)
        if context.scope is None or not (
            context.scope.start_frame <= frame <= context.scope.end_frame
        ):
            raise ValueError("Issue frame is outside the active Sequence scope.")
        return self._update(
            timeline_frame_index=frame,
            sequence_number=int(sequence_number),
            observation_ref="",
            output_kind="",
            entity_ref="",
            issue_code=str(issue_code),
        )

    def select_entity(
        self,
        context: SequenceContext,
        *,
        run_id: str,
        entity_ref: str,
        output_kind: str = "",
    ) -> SequenceSelection:
        self._require_bound_context(context)
        current = self._require_selection()
        if not entity_ref:
            raise ValueError("entity_ref must not be empty.")
        if not run_id or run_id != current.run_id:
            raise LookupError(
                "Entity belongs to another or unselected Sequence run."
            )
        return self._update(
            sequence_number=-1,
            observation_ref="",
            output_kind=str(output_kind or ""),
            entity_ref=str(entity_ref),
            issue_code="",
        )

    def _update(self, **changes) -> SequenceSelection:
        current = self._require_selection()
        candidate = replace(current, **changes)
        if candidate == current:
            return current
        self._selection = replace(
            candidate,
            revision=current.revision + 1,
        )
        return self._selection

    def _require_bound_context(self, context: SequenceContext) -> None:
        self._require_context(context)
        current = self._require_selection()
        if (
            self._context_identity != self._identity(context)
            or current.context_digest != context.digest
        ):
            raise RuntimeError(
                "Sequence selection command belongs to a stale context."
            )

    def _require_selection(self) -> SequenceSelection:
        if self._selection is None:
            raise RuntimeError("Sequence selection context is not bound.")
        return self._selection

    @staticmethod
    def _require_context(context: SequenceContext) -> None:
        if not isinstance(context, SequenceContext):
            raise TypeError("context must be a SequenceContext.")

    @staticmethod
    def _identity(context: SequenceContext) -> tuple[object, ...]:
        return (
            context.project_ref,
            context.project_revision,
            context.timeline_id,
            context.timeline_revision,
            context.source_snapshot_ref,
        )


__all__ = ["SequenceSelectionCoordinator"]
