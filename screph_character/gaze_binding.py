"""A low priority gaze target, resolved once by the actor's existing frame."""
from dataclasses import dataclass
import math

from PySide6.QtCore import QPointF

from .attention import TargetSnapshot


@dataclass
class GazeBinding:
    resolve: object
    identity: object
    head_weight: float = 1.

    def __post_init__(self):
        if not callable(self.resolve):
            raise TypeError("Gaze target must be a scene point resolver")
        if not math.isfinite(self.head_weight) or not 0 <= self.head_weight <= 1:
            raise ValueError("Gaze head weight must lie between zero and one")

    def snapshot(self):
        point = self.resolve()
        return TargetSnapshot(("incidental", self.identity),
                              None if point is None else QPointF(point))
