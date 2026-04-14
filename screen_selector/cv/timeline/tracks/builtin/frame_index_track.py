from __future__ import annotations

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)
from ...state import frame_to_timestamp_ms


class FrameIndexTrack(TimelineTrackProvider):
    def __init__(self) -> None:
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.frame_index",
            title="Visible Frames",
            order=0,
            height=44,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return self._descriptor

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="No frames",
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        visible_span = max(1, end_frame - start_frame + 1)
        bucket_count = min(8, max(3, visible_span))
        bucket_size = max(1, visible_span // bucket_count)

        items: list[TimelineTrackItem] = []
        for index in range(bucket_count):
            item_start = min(end_frame, start_frame + index * bucket_size)
            item_end = min(end_frame, item_start + bucket_size - 1)
            if index == bucket_count - 1:
                item_end = end_frame
            timestamp_ms = frame_to_timestamp_ms(item_start, context.frame_rate)
            items.append(
                TimelineTrackItem(
                    start_frame=item_start,
                    end_frame=item_end,
                    color="#2563eb" if index % 2 == 0 else "#1d4ed8",
                    label=f"F{item_start + 1}",
                    tooltip=f"{timestamp_ms} ms",
                    emphasis=item_start <= context.current_frame <= item_end,
                )
            )

        return TimelineTrackSlice(
            descriptor=self._descriptor,
            items=tuple(items),
            summary=(
                f"Visible range: {start_frame + 1}-{end_frame + 1} "
                f"({visible_span} frames)"
            ),
        )
