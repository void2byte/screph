"""Qt-free linked viewport state contract."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True, slots=True, kw_only=True)
class CanvasViewportState:
    pane_id: str
    source_revision: int
    scale: float
    center: tuple[float, float]
    viewport_size: tuple[int, int]
    cursor_canvas_point: tuple[float, float] | None = None
    update_origin: str
    update_revision: int

    def __post_init__(self) -> None:
        pane_id = str(self.pane_id or "").strip()
        origin = str(self.update_origin or "").strip()
        if not pane_id or not origin:
            raise ValueError("pane_id and update_origin must be non-empty")
        source_revision = int(self.source_revision)
        update_revision = int(self.update_revision)
        scale = float(self.scale)
        center = tuple(float(value) for value in self.center)
        viewport_size = tuple(int(value) for value in self.viewport_size)
        if source_revision < 0 or update_revision < 0:
            raise ValueError("viewport revisions must be non-negative")
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError("scale must be finite and positive")
        if len(center) != 2 or not all(math.isfinite(value) for value in center):
            raise ValueError("center must contain two finite values")
        if len(viewport_size) != 2 or any(value < 0 for value in viewport_size):
            raise ValueError("viewport_size must contain two non-negative values")
        cursor = self.cursor_canvas_point
        if cursor is not None:
            cursor = tuple(float(value) for value in cursor)
            if len(cursor) != 2 or not all(math.isfinite(value) for value in cursor):
                raise ValueError("cursor_canvas_point must contain two finite values")
        object.__setattr__(self, "pane_id", pane_id)
        object.__setattr__(self, "update_origin", origin)
        object.__setattr__(self, "source_revision", source_revision)
        object.__setattr__(self, "update_revision", update_revision)
        object.__setattr__(self, "scale", scale)
        object.__setattr__(self, "center", center)
        object.__setattr__(self, "viewport_size", viewport_size)
        object.__setattr__(self, "cursor_canvas_point", cursor)
