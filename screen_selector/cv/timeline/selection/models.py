from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class TimelineInterval:
    start_frame: int
    end_frame: int

    @property
    def normalized_start_frame(self) -> int:
        return min(self.start_frame, self.end_frame)

    @property
    def normalized_end_frame(self) -> int:
        return max(self.start_frame, self.end_frame)


@dataclass(frozen=True, slots=True)
class TimelineIntervalDraft:
    anchor_frame: int
    current_frame: int

    def to_interval(self) -> TimelineInterval:
        return TimelineInterval(self.anchor_frame, self.current_frame)


@dataclass(frozen=True, slots=True)
class TimelineIntervalSelection:
    interval: TimelineInterval | None = None
    is_draft: bool = False
    source: str = "user"
    selection_id: str = ""
    label: str = ""
    tags: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True, slots=True)
class TimelineSelectionSnapshot:
    selections: tuple[TimelineIntervalSelection, ...] = field(default_factory=tuple)
    active: TimelineIntervalSelection | None = None

    @property
    def display_selections(self) -> tuple[TimelineIntervalSelection, ...]:
        if self.active is None:
            return self.selections
        if self.active.selection_id and any(
            selection.selection_id == self.active.selection_id
            for selection in self.selections
        ):
            return self.selections
        return self.selections + (self.active,)
