"""Immutable image measurement objects."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF

from screen_selector.selector.domain.line_profile import LineProfile


@dataclass(frozen=True)
class LineMeasurement:
    measurement_id: str
    ordinal: int
    profile: LineProfile
    frame_ref: str = ""

    def __post_init__(self) -> None:
        if not str(self.measurement_id or "").strip():
            raise ValueError("Measurement id cannot be empty.")
        if int(self.ordinal) <= 0:
            raise ValueError("Measurement ordinal must be positive.")
        if not self.profile.available:
            raise ValueError("Line measurement requires a sampled profile.")

    @property
    def start(self) -> QPointF:
        return QPointF(self.profile.start)

    @property
    def end(self) -> QPointF:
        return QPointF(self.profile.end)
