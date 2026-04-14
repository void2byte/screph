from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import QWidget


@dataclass(slots=True)
class TimelineHostContext:
    host_id: str
    source_type: str
    parent_widget: QWidget | None
    playback_backend: object | None
    frame_source: object | None
    settings_provider: object | None
