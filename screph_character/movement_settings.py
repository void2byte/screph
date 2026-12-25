"""Character-owned movement defaults, shared by every RobotActor consumer."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class MovementSettings:
    """A new relocation captures these settings; an active trip never changes.

    Distance is max(abs(dx)/visible_width, abs(dy)/visible_height), in the
    actor's scene coordinates. Short trips use walking and vertical hover.
    These are component settings, not a demonstration-specific preference.
    """

    minimum_flight_fraction: float = .25

    @staticmethod
    def distance_fraction(start, goal, bounds):
        return max(abs(goal.x-start.x)/bounds.width, abs(goal.y-start.y)/bounds.height)

    def is_short(self, start, goal, bounds):
        return self.distance_fraction(start, goal, bounds) < self.minimum_flight_fraction

    def __post_init__(self):
        value = self.minimum_flight_fraction
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 < value <= 1):
            raise ValueError("Minimum flight fraction must be finite and in (0, 1]")
