from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class NormalizedFrameRange:
    start_frame: int
    end_frame: int

    @property
    def frame_count(self) -> int:
        return max(0, int(self.end_frame) - int(self.start_frame) + 1)


def normalize_frame_delete_ranges(
    ranges: Iterable[tuple[int, int]],
) -> tuple[NormalizedFrameRange, ...]:
    normalized: list[tuple[int, int]] = []
    for raw_range in ranges or ():
        if isinstance(raw_range, NormalizedFrameRange):
            normalized.append((raw_range.start_frame, raw_range.end_frame))
            continue
        try:
            raw_start, raw_end = raw_range
        except (TypeError, ValueError):
            continue
        try:
            start_frame = int(raw_start)
            end_frame = int(raw_end)
        except (TypeError, ValueError):
            continue
        if end_frame < start_frame:
            start_frame, end_frame = end_frame, start_frame
        if end_frame < 0:
            continue
        normalized.append((max(0, start_frame), max(0, end_frame)))
    if not normalized:
        return ()
    normalized.sort()
    merged: list[tuple[int, int]] = []
    for start_frame, end_frame in normalized:
        if not merged or start_frame > merged[-1][1] + 1:
            merged.append((start_frame, end_frame))
            continue
        previous_start, previous_end = merged[-1]
        merged[-1] = (previous_start, max(previous_end, end_frame))
    return tuple(
        NormalizedFrameRange(start_frame=start_frame, end_frame=end_frame)
        for start_frame, end_frame in merged
    )


def remap_frame_index_after_delete(
    frame_index: int,
    ranges: Iterable[tuple[int, int] | NormalizedFrameRange],
) -> int | None:
    range_items = tuple(ranges or ())
    normalized_ranges = (
        range_items
        if all(isinstance(item, NormalizedFrameRange) for item in range_items)
        else normalize_frame_delete_ranges(range_items)  # type: ignore[arg-type]
    )
    try:
        original_frame = max(0, int(frame_index))
    except (TypeError, ValueError):
        return None
    deleted_before = 0
    for delete_range in normalized_ranges:
        start_frame = int(delete_range.start_frame)
        end_frame = int(delete_range.end_frame)
        if start_frame <= original_frame <= end_frame:
            return None
        if end_frame < original_frame:
            deleted_before += delete_range.frame_count
    return max(0, original_frame - deleted_before)
