"""Owner-neutral pointer events for authoring on the existing Canvas."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CanvasPointerPhase(StrEnum):
    PRESS = "press"
    MOVE = "move"
    RELEASE = "release"
    DOUBLE_CLICK = "double_click"


@dataclass(frozen=True, slots=True)
class CanvasDocumentPointerEvent:
    """A pointer event expressed in canonical source-image coordinates."""

    phase: CanvasPointerPhase
    pane_id: str
    canvas_x: float
    canvas_y: float
    button: int
    buttons: int
    modifiers: int
    source_revision: int
    context_revision: int

    @property
    def canvas_position(self) -> tuple[float, float]:
        return (self.canvas_x, self.canvas_y)


__all__ = ["CanvasDocumentPointerEvent", "CanvasPointerPhase"]
