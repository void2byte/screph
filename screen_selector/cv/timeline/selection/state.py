from __future__ import annotations

from dataclasses import dataclass

from .models import TimelineIntervalDraft, TimelineIntervalSelection


@dataclass(slots=True)
class IntervalSelectionState:
    active: TimelineIntervalSelection | None = None
    draft: TimelineIntervalDraft | None = None
    selecting: bool = False
    selections: tuple[TimelineIntervalSelection, ...] = ()
