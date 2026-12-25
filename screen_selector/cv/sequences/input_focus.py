"""Pure resolution of method-declared sample, pair and window focus."""

from __future__ import annotations

from .contracts import (
    SequenceActiveInput,
    SequenceContext,
    SequenceFramePairRef,
    SequenceInputAnchorRole,
    SequenceInputBoundaryPolicy,
    SequenceInputPattern,
    SequenceInputPolicy,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
)


def default_sequence_input_policy(
    input_pattern: SequenceInputPattern,
) -> SequenceInputPolicy:
    """Return the conservative default for an explicitly declared pattern."""

    pattern = (
        input_pattern
        if isinstance(input_pattern, SequenceInputPattern)
        else SequenceInputPattern(str(input_pattern))
    )
    if pattern is SequenceInputPattern.FRAME_PAIR:
        return SequenceInputPolicy(
            input_pattern=pattern,
            minimum_samples=2,
            pair_delta=1,
            anchor_role=SequenceInputAnchorRole.TARGET,
            boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
        )
    if pattern is SequenceInputPattern.SLIDING_WINDOW:
        return SequenceInputPolicy(
            input_pattern=pattern,
            minimum_samples=3,
            look_behind=1,
            look_ahead=1,
            anchor_role=SequenceInputAnchorRole.CENTER,
            boundary_policy=SequenceInputBoundaryPolicy.CLIP,
        )
    return SequenceInputPolicy(
        input_pattern=pattern,
        minimum_samples=1,
        anchor_role=SequenceInputAnchorRole.SAMPLE,
        boundary_policy=SequenceInputBoundaryPolicy.REQUIRE_COMPLETE,
    )


def resolve_sequence_active_input(
    context: SequenceContext,
    policy: SequenceInputPolicy,
    *,
    anchor_frame: int | None = None,
) -> SequenceActiveInput | None:
    """Resolve one revision-bound input reference without materializing frames."""

    if not isinstance(context, SequenceContext):
        raise TypeError("context must be a SequenceContext.")
    if not isinstance(policy, SequenceInputPolicy):
        raise TypeError("policy must be a SequenceInputPolicy.")
    scope = context.scope
    if scope is None or not context.source_ready:
        return None
    anchor = scope.anchor_frame if anchor_frame is None else int(anchor_frame)
    if not scope.start_frame <= anchor <= scope.end_frame:
        raise ValueError("Input anchor is outside the active Sequence scope.")
    focus = _sample_ref(context, anchor)
    pattern = policy.input_pattern

    if pattern is SequenceInputPattern.FRAME_PAIR:
        return _resolve_pair(context, policy, focus)
    if pattern is SequenceInputPattern.SLIDING_WINDOW:
        return _resolve_window(context, policy, focus)

    previous_anchor, next_anchor = _neighbor_anchors(
        anchor,
        scope.start_frame,
        scope.end_frame,
    )
    return SequenceActiveInput(
        input_pattern=pattern,
        policy=policy,
        focus_sample=focus,
        input_ref=focus,
        complete=True,
        previous_anchor_frame=previous_anchor,
        next_anchor_frame=next_anchor,
    )


def _resolve_pair(
    context: SequenceContext,
    policy: SequenceInputPolicy,
    focus: SequenceTimelineSampleRef,
) -> SequenceActiveInput:
    assert context.scope is not None
    scope = context.scope
    anchor = focus.timeline_frame_index
    if policy.anchor_role is SequenceInputAnchorRole.REFERENCE:
        reference_frame = anchor
        target_frame = anchor + policy.pair_delta
        minimum_anchor = scope.start_frame
        maximum_anchor = scope.end_frame - policy.pair_delta
        before_code = ""
        after_code = "sequence_pair_target_outside_scope"
    else:
        reference_frame = anchor - policy.pair_delta
        target_frame = anchor
        minimum_anchor = scope.start_frame + policy.pair_delta
        maximum_anchor = scope.end_frame
        before_code = "sequence_pair_reference_outside_scope"
        after_code = ""

    issue_codes = []
    if reference_frame < scope.start_frame and before_code:
        issue_codes.append(before_code)
    if target_frame > scope.end_frame and after_code:
        issue_codes.append(after_code)
    input_ref = None
    if not issue_codes:
        input_ref = SequenceFramePairRef(
            reference=_sample_ref(context, reference_frame),
            target=_sample_ref(context, target_frame),
            anchor_role=policy.anchor_role,
        )
    previous_anchor, next_anchor = _valid_neighbor_anchors(
        anchor,
        minimum_anchor,
        maximum_anchor,
    )
    return SequenceActiveInput(
        input_pattern=policy.input_pattern,
        policy=policy,
        focus_sample=focus,
        input_ref=input_ref,
        complete=input_ref is not None,
        issue_codes=tuple(issue_codes),
        previous_anchor_frame=previous_anchor,
        next_anchor_frame=next_anchor,
    )


def _resolve_window(
    context: SequenceContext,
    policy: SequenceInputPolicy,
    focus: SequenceTimelineSampleRef,
) -> SequenceActiveInput:
    assert context.scope is not None
    scope = context.scope
    anchor = focus.timeline_frame_index
    requested_start = anchor - policy.look_behind
    requested_end = anchor + policy.look_ahead
    actual_start = max(scope.start_frame, requested_start)
    actual_end = min(scope.end_frame, requested_end)
    clipped_before = max(0, scope.start_frame - requested_start)
    clipped_after = max(0, requested_end - scope.end_frame)
    window = SequenceWindowRef(
        first=_sample_ref(context, actual_start),
        last=_sample_ref(context, actual_end),
        anchor=focus,
        requested_start_frame=requested_start,
        requested_end_frame=requested_end,
        clipped_before=clipped_before,
        clipped_after=clipped_after,
    )
    issue_codes = []
    if clipped_before:
        issue_codes.append("sequence_window_clipped_before")
    if clipped_after:
        issue_codes.append("sequence_window_clipped_after")
    if window.frame_count < policy.minimum_samples:
        issue_codes.append("sequence_window_insufficient_samples")
    requires_complete = (
        policy.boundary_policy
        is SequenceInputBoundaryPolicy.REQUIRE_COMPLETE
    )
    complete = bool(
        window.frame_count >= policy.minimum_samples
        and (not requires_complete or not window.clipped)
    )
    if requires_complete:
        minimum_anchor = scope.start_frame + policy.look_behind
        maximum_anchor = scope.end_frame - policy.look_ahead
    else:
        minimum_anchor = scope.start_frame
        maximum_anchor = scope.end_frame
    previous_anchor, next_anchor = _valid_neighbor_anchors(
        anchor,
        minimum_anchor,
        maximum_anchor,
    )
    return SequenceActiveInput(
        input_pattern=policy.input_pattern,
        policy=policy,
        focus_sample=focus,
        input_ref=window,
        complete=complete,
        issue_codes=tuple(issue_codes),
        previous_anchor_frame=previous_anchor,
        next_anchor_frame=next_anchor,
    )


def _sample_ref(
    context: SequenceContext,
    frame_index: int,
) -> SequenceTimelineSampleRef:
    return SequenceTimelineSampleRef(
        context_digest=context.digest,
        timeline_id=context.timeline_id,
        timeline_revision=context.timeline_revision,
        timeline_frame_index=int(frame_index),
    )


def _neighbor_anchors(
    anchor: int,
    minimum: int,
    maximum: int,
) -> tuple[int | None, int | None]:
    return (
        anchor - 1 if anchor > minimum else None,
        anchor + 1 if anchor < maximum else None,
    )


def _valid_neighbor_anchors(
    anchor: int,
    minimum: int,
    maximum: int,
) -> tuple[int | None, int | None]:
    if maximum < minimum:
        return None, None
    previous = anchor - 1 if anchor - 1 >= minimum else None
    next_frame = anchor + 1 if anchor + 1 <= maximum else None
    if anchor < minimum:
        next_frame = minimum
    elif anchor > maximum:
        previous = maximum
    return previous, next_frame


__all__ = [
    "default_sequence_input_policy",
    "resolve_sequence_active_input",
]
