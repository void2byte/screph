"""Recording-only defect heuristics; imported/runtime XML remains untouched."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Sequence


class DefectCode(str, Enum):
    DURATION = "duration"
    PAUSE = "pause"
    JUMP = "jump"
    SPARSE = "sparse"
    INVALID = "invalid"


@dataclass(frozen=True)
class TrackDefect:
    code: DefectCode
    measured: float = 0
    limit: float = 0


@dataclass(frozen=True)
class TrackQualityPolicy:
    max_duration_ms: int = 8000
    max_gap_ms: int = 1200
    min_points: int = 3

    def inspect(
        self,
        points: Sequence[tuple[int, int]],
        times: Sequence[int],
        *,
        field_diagonal: float,
        elapsed_ms: int | None = None,
        finished: bool = False,
    ) -> TrackDefect | None:
        if not points:
            return None
        duration = elapsed_ms if elapsed_ms is not None else times[-1] - times[0]
        if duration > self.max_duration_ms:
            return TrackDefect(DefectCode.DURATION, duration, self.max_duration_ms)
        if len(times) > 1:
            # Incremental recording checks only the newest edge. Finished tracks
            # are checked as a whole once before they enter the collection.
            gaps = (
                [b - a for a, b in zip(times, times[1:])]
                if finished
                else [times[-1] - times[-2]]
            )
            largest_gap = max(gaps)
            if largest_gap > self.max_gap_ms:
                return TrackDefect(DefectCode.PAUSE, largest_gap, self.max_gap_ms)
        if elapsed_ms is not None and elapsed_ms - times[-1] > self.max_gap_ms:
            return TrackDefect(
                DefectCode.PAUSE, elapsed_ms - times[-1], self.max_gap_ms
            )
        step_limit = max(240.0, field_diagonal * 0.15)
        if len(points) > 1:
            edges = zip(points, points[1:]) if finished else [(points[-2], points[-1])]
            largest_step = max(math.dist(a, b) for a, b in edges)
            if largest_step > step_limit:
                return TrackDefect(DefectCode.JUMP, largest_step, step_limit)
        if finished and len(points) < self.min_points:
            return TrackDefect(DefectCode.SPARSE, len(points), self.min_points)
        return None
