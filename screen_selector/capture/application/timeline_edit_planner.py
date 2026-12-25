"""Plan destructive edits over the capture media timeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from screen_selector.capture.domain.external_sources import SOURCE_KIND_VIDEO_FILE


@dataclass(frozen=True, slots=True)
class TimelineDeleteRange:
    start_frame: int
    end_frame: int

    @property
    def frame_count(self) -> int:
        return max(0, int(self.end_frame) - int(self.start_frame) + 1)


@dataclass(frozen=True, slots=True)
class TimelineSourceDeleteSegment:
    source_path: str
    source_kind: str
    asset_id: str
    clip_id: str
    global_start_frame: int
    global_end_frame: int
    local_start_frame: int
    local_end_frame: int

    @property
    def frame_count(self) -> int:
        return max(0, int(self.global_end_frame) - int(self.global_start_frame) + 1)


@dataclass(frozen=True, slots=True)
class VideoSourceDeletePlan:
    source_path: str
    asset_id: str
    local_ranges: tuple[TimelineDeleteRange, ...]
    global_ranges: tuple[TimelineDeleteRange, ...]
    segments: tuple[TimelineSourceDeleteSegment, ...]

    @property
    def deleted_frame_count(self) -> int:
        return sum(segment.frame_count for segment in self.segments)

    @property
    def source_label(self) -> str:
        return Path(self.source_path).name or self.source_path


@dataclass(frozen=True, slots=True)
class TimelineDeletePlan:
    requested_ranges: tuple[TimelineDeleteRange, ...]
    segments: tuple[TimelineSourceDeleteSegment, ...]
    video_sources: tuple[VideoSourceDeletePlan, ...]

    @property
    def deleted_frame_count(self) -> int:
        return sum(segment.frame_count for segment in self.segments)

    @property
    def requires_video_cut(self) -> bool:
        return bool(self.video_sources)

    @property
    def video_segments(self) -> tuple[TimelineSourceDeleteSegment, ...]:
        return tuple(
            segment
            for segment in self.segments
            if segment.source_kind == SOURCE_KIND_VIDEO_FILE
        )

    @property
    def non_video_segments(self) -> tuple[TimelineSourceDeleteSegment, ...]:
        return tuple(
            segment
            for segment in self.segments
            if segment.source_kind != SOURCE_KIND_VIDEO_FILE
        )

    @property
    def requires_non_video_delete(self) -> bool:
        return bool(self.non_video_segments)


def normalize_timeline_delete_ranges(
    ranges: Iterable[tuple[int, int] | TimelineDeleteRange],
) -> tuple[TimelineDeleteRange, ...]:
    normalized: list[tuple[int, int]] = []
    for raw_range in ranges or ():
        if isinstance(raw_range, TimelineDeleteRange):
            raw_start = raw_range.start_frame
            raw_end = raw_range.end_frame
        else:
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
        TimelineDeleteRange(start_frame=start_frame, end_frame=end_frame)
        for start_frame, end_frame in merged
    )


def build_timeline_delete_plan(
    ranges: Iterable[tuple[int, int] | TimelineDeleteRange],
    media_clips: Iterable[Mapping[str, object]],
) -> TimelineDeletePlan:
    requested_ranges = normalize_timeline_delete_ranges(ranges)
    if not requested_ranges:
        return TimelineDeletePlan((), (), ())

    segments: list[TimelineSourceDeleteSegment] = []
    for clip in media_clips or ():
        try:
            clip_start = int(clip.get("start_frame", 0) or 0)
            clip_end = int(clip.get("end_frame", clip_start) or clip_start)
            source_start = int(clip.get("source_start_frame", 0) or 0)
        except (TypeError, ValueError):
            continue
        if clip_end < clip_start:
            clip_start, clip_end = clip_end, clip_start
        for delete_range in requested_ranges:
            intersection_start = max(clip_start, delete_range.start_frame)
            intersection_end = min(clip_end, delete_range.end_frame)
            if intersection_end < intersection_start:
                continue
            local_start = source_start + intersection_start - clip_start
            local_end = source_start + intersection_end - clip_start
            segments.append(
                TimelineSourceDeleteSegment(
                    source_path=str(clip.get("source_path") or ""),
                    source_kind=str(clip.get("source_kind") or ""),
                    asset_id=str(clip.get("asset_id") or ""),
                    clip_id=str(clip.get("clip_id") or ""),
                    global_start_frame=intersection_start,
                    global_end_frame=intersection_end,
                    local_start_frame=local_start,
                    local_end_frame=local_end,
                )
            )

    return TimelineDeletePlan(
        requested_ranges=requested_ranges,
        segments=tuple(segments),
        video_sources=_build_video_source_delete_plans(segments),
    )


def _build_video_source_delete_plans(
    segments: Iterable[TimelineSourceDeleteSegment],
) -> tuple[VideoSourceDeletePlan, ...]:
    grouped: dict[tuple[str, str], list[TimelineSourceDeleteSegment]] = {}
    for segment in segments:
        if segment.source_kind != SOURCE_KIND_VIDEO_FILE:
            continue
        key = (segment.source_path, segment.asset_id)
        grouped.setdefault(key, []).append(segment)

    plans: list[VideoSourceDeletePlan] = []
    for (source_path, asset_id), source_segments in grouped.items():
        local_ranges = normalize_timeline_delete_ranges(
            (segment.local_start_frame, segment.local_end_frame)
            for segment in source_segments
        )
        global_ranges = normalize_timeline_delete_ranges(
            (segment.global_start_frame, segment.global_end_frame)
            for segment in source_segments
        )
        plans.append(
            VideoSourceDeletePlan(
                source_path=source_path,
                asset_id=asset_id,
                local_ranges=local_ranges,
                global_ranges=global_ranges,
                segments=tuple(source_segments),
            )
        )
    return tuple(
        sorted(
            plans,
            key=lambda plan: (plan.source_label.lower(), plan.asset_id),
        )
    )
