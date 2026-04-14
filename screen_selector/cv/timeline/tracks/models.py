from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class TimelineTrackContext:
    frame_count: int
    frame_rate: float
    current_frame: int
    current_timestamp_ms: int
    visible_start_frame: int
    visible_end_frame: int
    zoom_level: float


@dataclass(frozen=True, slots=True)
class TimelineTrackDescriptor:
    track_id: str
    title: str
    order: int = 0
    height: int = 40


@dataclass(frozen=True, slots=True)
class TimelineTrackItem:
    start_frame: int
    end_frame: int
    color: str
    label: str = ""
    tooltip: str = ""
    emphasis: bool = False


@dataclass(frozen=True, slots=True)
class TimelineTrackSlice:
    descriptor: TimelineTrackDescriptor
    items: tuple[TimelineTrackItem, ...] = field(default_factory=tuple)
    summary: str = ""
