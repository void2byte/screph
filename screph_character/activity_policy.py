"""Relocation intent from real action scopes, without Qt or a wall clock.

All ``now`` values are seconds from one monotonic *active* clock: the consumer
freezes that clock while paused. BEGIN/END delimit actual work, including a
long action which has no intermediate events. Cursor observations alone are
not activity. Scene changes clear scopes but retain attention and cooldown;
reset only when replacing the host or rebasing time.

The policy recommends a region, never a destination or queued movement. The
consumer resolves geometry and calls ``commit`` only after accepting a move.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Hashable

from .robot_interactions.geometry import Point, Rect


@dataclass(frozen=True)
class ActivityDecision:
    """Current work region and the actual accumulated work behind the intent."""

    key: Hashable
    region: Rect
    active_seconds: float
    generation: int
    quadrant: tuple[int, int]
    quadrant_region: Rect
    proximity_region: Rect | None = None


def _center(region: Rect) -> Point:
    return Point(region.left / 2 + region.right / 2,
                 region.top / 2 + region.bottom / 2)


class ActivityPolicy:
    """Bounded action scopes with sustained-quarter or semantic proximity intent.

    Actions in the same quarter share work across gaps no longer than
    ``max_gap``. Gaps do not count as work. Crossing a dividing line beyond
    ``seam_hysteresis`` begins a fresh dwell. Once attended, a quarter never
    requests small adjustments as targets move within it, even across scenes.

    Overlapping scopes select the most recently begun action; updating an
    older scope does not steal attention. At most ``max_scopes`` are retained;
    excess BEGINs discard the oldest scope, so forgotten ENDs cannot grow
    memory without bound. An open scope intentionally does not expire: its
    END is required to distinguish a long action from an abandoned source.

    ``proximity_fraction`` enables immediate work-point following for semantic
    action scopes. It bypasses quarter dwell/cooldown and compares both axes
    with the supplied body center. Its consumer must exclude pointer transit.
    """

    def __init__(self, *, bounds: Rect, dwell_seconds: float = 3., max_gap: float = .8,
                 seam_hysteresis: float = 24., min_relocation_interval: float = 6.,
                 max_scopes: int = 32, proximity_fraction: float | None = None):
        self._validate_bounds(bounds)
        values = (dwell_seconds, max_gap, seam_hysteresis,
                  min_relocation_interval)
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("Activity thresholds must be finite and nonnegative")
        if not isinstance(max_scopes, int) or isinstance(max_scopes, bool) or max_scopes < 1:
            raise ValueError("max_scopes must be a positive integer")
        if proximity_fraction is not None and (not math.isfinite(proximity_fraction)
                or not 0 < proximity_fraction <= 1):
            raise ValueError("Proximity fraction must be finite and between zero and one")
        self.proximity_fraction = proximity_fraction
        self.dwell_seconds = dwell_seconds
        self.max_gap = max_gap
        self.seam_hysteresis = seam_hysteresis
        self.min_relocation_interval = min_relocation_interval
        self.bounds = bounds
        self.max_scopes = max_scopes
        self._generation = 0
        self.reset()

    def reset(self) -> None:
        """Drop all state on a host/clock change; permits rebasing time."""
        self._scopes: dict[Hashable, Rect] = {}
        self._last_now: float | None = None
        self._last_active: float | None = None
        self._last_move: float | None = None
        self._attention: tuple[int, int] | None = None
        self._clear_dwell()

    def clear_scopes(self, now: float) -> None:
        """End a scene without forgetting its attended quarter or cooldown."""
        self._advance(now)
        self._scopes.clear()
        self._last_active = None
        self._clear_dwell()

    @property
    def attention_quadrant(self) -> tuple[int, int] | None:
        return self._attention

    def set_bounds(self, bounds: Rect, now: float) -> None:
        """Refresh real scene bounds and reclassify live work after a resize."""
        self._validate_bounds(bounds)
        self._advance(now)
        if bounds != self.bounds:
            self.bounds = bounds
            self._proposal = None
            self._sync_region(now)

    def quadrant_at(self, point: Point, *, previous=None) -> tuple[int, int]:
        """Return (column, row), retaining a prior side near dividing lines."""
        center = _center(self.bounds)
        margin_x = min(self.seam_hysteresis, self.bounds.width / 8)
        margin_y = min(self.seam_hysteresis, self.bounds.height / 8)
        column = int(point.x >= center.x)
        row = int(point.y >= center.y)
        if previous is not None:
            if abs(point.x - center.x) <= margin_x:
                column = previous[0]
            if abs(point.y - center.y) <= margin_y:
                row = previous[1]
        return column, row

    def quadrant_region(self, quadrant: tuple[int, int]) -> Rect:
        center = _center(self.bounds)
        column, row = quadrant
        return Rect(center.x if column else self.bounds.left,
                    center.y if row else self.bounds.top,
                    self.bounds.right if column else center.x,
                    self.bounds.bottom if row else center.y)

    @property
    def active_count(self) -> int:
        return len(self._scopes)

    @property
    def active_seconds(self) -> float:
        """Accumulated work as of the latest supplied timestamp."""
        return self._dwell

    def begin(self, key: Hashable, region: Rect, now: float) -> None:
        """Open actual work; an existing key is replaced and becomes newest."""
        self._validate_region(region)
        hash(key)
        self._advance(now)
        self._scopes.pop(key, None)
        if len(self._scopes) >= self.max_scopes:
            del self._scopes[next(iter(self._scopes))]
        self._scopes[key] = region
        self._sync_region(now)

    def end(self, key: Hashable, now: float) -> None:
        """Close a scope; an unknown/already-ended key is harmless."""
        hash(key)
        self._advance(now)
        self._scopes.pop(key, None)
        self._sync_region(now)

    def update(self, key: Hashable, region: Rect, now: float) -> bool:
        """Refresh an open action's region, never open activity implicitly."""
        self._validate_region(region)
        hash(key)
        self._advance(now)
        if key not in self._scopes:
            return False
        self._scopes[key] = region
        self._sync_region(now)
        return True

    def decision(self, now: float,
                 current_position: Point | None = None) -> ActivityDecision | None:
        """Recommend sustained work, or an immediate semantic proximity correction.

        Repeated samples return the same proposal until accepted or invalidated.
        No proposal survives an ended scope, quarter change, or reset. Supplying
        the character position suppresses travel already in the work quarter.
        Destination and route choice belong to the caller.
        """
        if current_position is not None and not all(
                math.isfinite(value) for value in (current_position.x, current_position.y)):
            raise ValueError("Character position must be finite")
        self._advance(now)
        if self.proximity_fraction is not None:
            # Only semantic action scopes enable this mode. Neither raw cursor
            # samples nor transit can open one. Nearness is measured per axis
            # from the semantic work point, including within the same quarter.
            if not self._scopes:
                self._proposal = None
                return None
            key = next(reversed(self._scopes))
            region = self._scopes[key]
            center = _center(region)
            near = Rect(center.x-self.bounds.width*self.proximity_fraction,
                        center.y-self.bounds.height*self.proximity_fraction,
                        center.x+self.bounds.width*self.proximity_fraction,
                        center.y+self.bounds.height*self.proximity_fraction)
            if current_position is not None and near.contains(current_position):
                self._proposal = None
                return None
            if self._proposal is None:
                self._proposal = ActivityDecision(key, region, self._dwell, self._generation,
                    self._quadrant, self.quadrant_region(self._quadrant), near)
            return self._proposal
        if current_position is not None:
            # A cancelled trip or a later explicit cue can leave the attended
            # quarter. Check the resting pose; callers do not sample in transit.
            self._attention = self.quadrant_at(current_position, previous=self._attention)
        if not self._scopes or self._quadrant == self._attention:
            self._proposal = None
            return None
        if self._dwell <= self.dwell_seconds:
            return None
        if self._last_move is not None and now - self._last_move < self.min_relocation_interval:
            return None
        key = next(reversed(self._scopes))
        region = self._scopes[key]
        if self._proposal is None:
            self._proposal = ActivityDecision(key, region, self._dwell, self._generation,
                                             self._quadrant, self.quadrant_region(self._quadrant))
        return self._proposal

    def commit(self, decision: ActivityDecision, now: float) -> bool:
        """Consume a live proposal after a move is accepted, starting cooldown.

        Returns false for a stale, ended, reset or already-committed proposal.
        An attended quarter does not recommend small repositioning. A supplied
        resting position outside it may request a return after the cooldown.
        """
        self._advance(now)
        if (self._proposal is None or decision is not self._proposal
                or not self._scopes or (self.proximity_fraction is None and self._quadrant == self._attention)):
            return False
        self._attention = self._quadrant
        self._proposal = None
        self._last_move = now
        return True

    @staticmethod
    def _validate_region(region: Rect) -> None:
        if (not all(math.isfinite(value) for value in
                    (region.left, region.top, region.right, region.bottom))
                or region.right < region.left or region.bottom < region.top):
            raise ValueError("Activity region must have finite ordered bounds")

    @classmethod
    def _validate_bounds(cls, bounds: Rect) -> None:
        cls._validate_region(bounds)
        if bounds.width <= 0 or bounds.height <= 0:
            raise ValueError("World bounds must have positive width and height")

    def _clear_dwell(self) -> None:
        self._quadrant: tuple[int, int] | None = None
        self._dwell = 0.
        self._proposal: ActivityDecision | None = None
        self._generation += 1

    def _advance(self, now: float) -> None:
        if not math.isfinite(now) or now < 0:
            raise ValueError("Active time must be finite and nonnegative")
        if self._last_now is not None and now < self._last_now:
            raise ValueError("Active time must be monotonic; reset before rebasing")
        if self._scopes:
            if self._last_now is not None:
                self._dwell += now - self._last_now
            self._last_active = now
        elif (self._quadrant is not None and self._last_active is not None
              and now - self._last_active > self.max_gap):
            self._clear_dwell()
        self._last_now = now

    def _sync_region(self, now: float) -> None:
        if not self._scopes:
            self._proposal = None
            return
        key = next(reversed(self._scopes))
        region = self._scopes[key]
        quadrant = self.quadrant_at(_center(region), previous=self._quadrant or self._attention)
        if self._quadrant != quadrant:
            self._clear_dwell()
            self._quadrant = quadrant
        if self._proposal is not None and (
                self._proposal.key != key or self._proposal.region != region):
            self._proposal = None
        self._last_active = now
