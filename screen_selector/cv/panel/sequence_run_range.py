"""Which timeline frames a Video CV run freezes, and where that range comes from.

The launch and the pre-launch summary resolve the range with the same function,
so the description the user reads cannot drift from the frozen input. The
module owns no state: Capture owns the timeline selection and playhead, the
workspace owns its manual range fields.
"""

from __future__ import annotations

from dataclasses import dataclass

WINDOW_PREVIEW_RADIUS = 5

ORIGIN_ACTIVE_INTERVAL = "active_interval"
ORIGIN_MANUAL = "manual"
ORIGIN_CLIP = "clip"
ORIGIN_TIMELINE = "timeline"
ORIGIN_WINDOW = "window"
ORIGIN_LIVE = "live"


@dataclass(frozen=True, slots=True)
class SequenceRunRange:
    """Inclusive timeline frame indexes of one prepared run."""

    origin: str
    start_frame: int
    end_frame: int
    request_start_frame: int
    request_end_frame: int

    @property
    def frame_count(self) -> int:
        return max(0, self.request_end_frame - self.request_start_frame + 1)

    def sampled_frame_count(self, stride: int) -> int:
        stride = max(1, int(stride))
        return (self.frame_count + stride - 1) // stride

    @property
    def has_roll(self) -> bool:
        return (self.request_start_frame, self.request_end_frame) != (
            self.start_frame, self.end_frame,
        )


def resolve_sequence_run_range(
    *,
    scope: str,
    manual_range: tuple[int, int],
    active_interval: tuple[int, int] | None,
    clip_range: tuple[int, int] | None,
    current_frame: int,
    maximum_frame: int,
    pre_roll: int = 0,
    post_roll: int = 0,
) -> SequenceRunRange:
    """Resolve the range of ``scope`` exactly as the launch submits it.

    ``offline_range`` uses the active timeline interval when one exists and the
    manual fields otherwise. Other selected intervals never join the run: a
    stateful method must not receive disjoint ranges as one sequence.
    """
    maximum_frame = max(0, int(maximum_frame))
    start_frame, end_frame = int(manual_range[0]), int(manual_range[1])
    origin = ORIGIN_MANUAL
    if scope == "offline_range":
        if active_interval is not None:
            start_frame, end_frame = sorted(int(value) for value in active_interval)
            origin = ORIGIN_ACTIVE_INTERVAL
    elif scope == "offline_timeline":
        start_frame, end_frame = 0, maximum_frame
        origin = ORIGIN_TIMELINE
    elif scope == "offline_clip":
        if clip_range is None:
            raise LookupError("The playhead is not placed inside a timeline clip.")
        start_frame, end_frame = int(clip_range[0]), int(clip_range[1])
        origin = ORIGIN_CLIP
    elif scope == "window_preview":
        start_frame = max(0, int(current_frame) - WINDOW_PREVIEW_RADIUS)
        end_frame = min(maximum_frame, int(current_frame) + WINDOW_PREVIEW_RADIUS)
        origin = ORIGIN_WINDOW
    elif scope == "live":
        origin = ORIGIN_LIVE
    return SequenceRunRange(
        origin=origin,
        start_frame=start_frame,
        end_frame=end_frame,
        request_start_frame=max(0, start_frame - max(0, int(pre_roll))),
        request_end_frame=min(maximum_frame, end_frame + max(0, int(post_roll))),
    )


def hidden_frame_count(projection: object | None, start_frame: int, end_frame: int) -> int:
    """Frames of a range that the timeline's view filter does not display.

    The filter changes presentation and playback only. A run freezes the whole
    continuous range, so these frames are processed although they are hidden.
    """
    if projection is None or not getattr(projection, "is_filtered", False):
        return 0
    if end_frame < start_frame:
        return 0
    shown = int(projection.count_in_range(start_frame, end_frame))
    return max(0, end_frame - start_frame + 1 - shown)
