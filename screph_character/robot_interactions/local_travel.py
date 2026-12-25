"""Bounded short travel: horizontal footsteps, then a small vertical hover jet."""
from dataclasses import dataclass
import math

from .geometry import Point
from .planner import SegmentMotion


@dataclass(frozen=True)
class LocalTravelSegment:
    start: Point
    end: Point
    duration: float
    action: str
    airborne: bool = False
    lift: float = 0.
    obstacle_key: str = ""

    def motion(self, elapsed):
        t = max(0., min(1., elapsed/self.duration))
        progress = t*t*t*(10+t*(-15+6*t))
        velocity = 30*t*t*(1-t)*(1-t)/self.duration
        acceleration = 60*t*(1-t)*(1-2*t)/self.duration**2
        dx, dy = self.end.x-self.start.x, self.end.y-self.start.y
        return SegmentMotion(
            Point(self.start.x+dx*progress, self.start.y+dy*progress),
            Point(dx*velocity, dy*velocity), Point(dx*acceleration, dy*acceleration),
            "hover" if self.airborne else "", .35 if self.airborne else 0.)


def local_travel_segments(start, goal, *, duration):
    if (not math.isfinite(duration) or duration <= 0
            or not all(math.isfinite(value) for value in (start.x, start.y, goal.x, goal.y))):
        raise ValueError("Local travel endpoints and positive duration must be finite")
    dx, dy = abs(goal.x-start.x), abs(goal.y-start.y)
    if dx == 0 and dy == 0:
        return (LocalTravelSegment(start, goal, duration, "idle"),)
    corner = Point(goal.x, start.y)
    parts = []
    if dx:
        parts.append(LocalTravelSegment(start, corner, duration*dx/(dx+dy), "walk"))
    if dy:
        parts.append(LocalTravelSegment(corner, goal, duration*dy/(dx+dy), "hover", True))
    return tuple(parts)
