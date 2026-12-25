"""Immutable line-profile result sampled from an explicit canvas pixel layer."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF


@dataclass(frozen=True)
class LineProfile:
    start: QPointF
    end: QPointF
    distance: tuple[float, ...] = ()
    x: tuple[int, ...] = ()
    y: tuple[int, ...] = ()
    red: tuple[int, ...] = ()
    green: tuple[int, ...] = ()
    blue: tuple[int, ...] = ()
    luminance: tuple[float, ...] = ()
    source_ref: str = ""
    sampled_layer: str = "source"

    @property
    def sample_count(self) -> int:
        return len(self.distance)

    @property
    def available(self) -> bool:
        return self.sample_count > 0
