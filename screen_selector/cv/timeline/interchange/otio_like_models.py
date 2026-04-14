from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class OtioLikeTimeRange:
    start_frame: int
    duration_frames: int


@dataclass(frozen=True, slots=True)
class OtioLikeMarker:
    marker_id: str
    name: str
    start_frame: int
    end_frame: int
    color: str = "RED"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OtioLikeClip:
    clip_id: str
    name: str
    source_range: OtioLikeTimeRange
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OtioLikeTrack:
    track_id: str
    name: str
    kind: str
    clips: tuple[OtioLikeClip, ...] = ()
    markers: tuple[OtioLikeMarker, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OtioLikeTimeline:
    timeline_id: str
    name: str
    frame_rate: float
    frame_count: int
    tracks: tuple[OtioLikeTrack, ...]
    metadata: dict[str, Any] = field(default_factory=dict)
