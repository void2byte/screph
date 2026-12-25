"""History contains acknowledged explicit jumps, never incidental selection."""
from __future__ import annotations

from dataclasses import dataclass
from .contracts import CodeAnchor, ObjectRef


@dataclass(frozen=True)
class NavigationPoint:
    object_ref: ObjectRef | None = None
    anchor: CodeAnchor | None = None


class NavigationHistory:
    def __init__(self, limit=100):
        self.limit = limit
        self.points: list[NavigationPoint] = []
        self.position = -1

    def record(self, origin: NavigationPoint | None, destination: NavigationPoint):
        del self.points[self.position + 1:]
        if origin is not None and (not self.points or self.points[-1] != origin):
            self.points.append(origin)
        if not self.points or self.points[-1] != destination:
            self.points.append(destination)
        self.points = self.points[-self.limit:]
        self.position = len(self.points) - 1

    def target(self, direction: int) -> tuple[int, NavigationPoint] | None:
        index = self.position + direction
        return (index, self.points[index]) if 0 <= index < len(self.points) else None

    def acknowledge(self, position: int):
        if not 0 <= position < len(self.points):
            raise ValueError("Navigation history changed")
        self.position = position
