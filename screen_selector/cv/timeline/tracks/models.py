from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from PySide6.QtGui import QImage


@dataclass(frozen=True, slots=True)
class TimelineTrackContext:
    frame_count: int
    frame_rate: float
    current_frame: int
    current_timestamp_ms: int
    visible_start_frame: int
    visible_end_frame: int
    zoom_level: float
    viewport_width: int = 0


@dataclass(frozen=True, slots=True)
class TimelineTrackDescriptor:
    track_id: str
    title: str
    order: int = 0
    height: int = 40
    render_mode: str = "intervals"


@dataclass(frozen=True, slots=True)
class TimelineTrackItem:
    start_frame: int
    end_frame: int
    color: str
    label: str = ""
    tooltip: str = ""
    emphasis: bool = False
    thumbnail_image: QImage | None = None
    anchor_frame: int | None = None
    icon_name: str = ""
    badge_color: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    visual_metadata: Mapping[str, Any] = field(default_factory=dict)
    item_id: str = ""
    edit_capabilities: tuple[str, ...] = ()
    annotation_label: str = ""


@dataclass(frozen=True, slots=True)
class TimelineTrackSlice:
    descriptor: TimelineTrackDescriptor
    items: tuple[TimelineTrackItem, ...] = field(default_factory=tuple)
    summary: str = ""
