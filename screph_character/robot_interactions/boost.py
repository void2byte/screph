"""Direct afterburner travel, independent of UI obstacle geometry."""
from dataclasses import dataclass
import math

from .geometry import Point
from .planner import SegmentMotion


@dataclass(frozen=True)
class BoostSegment:
    start: Point
    end: Point
    duration: float
    action: str = "boost"
    airborne: bool = True
    lift: float = 0.
    obstacle_key: str = ""
    lean: float = 90.

    def motion(self, elapsed):
        t = max(0., min(1., elapsed / self.duration))
        # Quintic ease has no velocity/acceleration discontinuity at either end.
        p = t*t*t*(10 + t*(-15 + 6*t))
        v = 30*t*t*(1-t)*(1-t) / self.duration
        a = 60*t*(1-t)*(1-2*t) / self.duration**2
        dx, dy = self.end.x-self.start.x, self.end.y-self.start.y
        phase = "ignite" if t < .14 else "settle" if t > .82 else "brake" if t > .5 else "accelerate"
        thrust = 2.4 * min(1., t/.10, (1-t)/.18)
        return SegmentMotion(Point(self.start.x+dx*p, self.start.y+dy*p),
                             Point(dx*v, dy*v), Point(dx*a, dy*a), phase, thrust)


def boost_segment(start, goal, *, duration):
    """One exact leg with the caller's complete time budget, without planning."""
    if (not math.isfinite(duration) or duration <= 0
            or not all(math.isfinite(value) for value in (start.x, start.y, goal.x, goal.y))):
        raise ValueError("Boost endpoints and positive duration must be finite")
    dx, dy = goal.x-start.x, goal.y-start.y
    lateral = abs(dx) >= abs(dy)*1.5 and abs(dx) > 1e-7
    lean = (90. if dx >= 0 else -90.) if lateral else 0.
    return BoostSegment(start, goal, duration, lean=lean)
