from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import TimelineTrackContext, TimelineTrackDescriptor, TimelineTrackSlice


@runtime_checkable
class TimelineTrackProvider(Protocol):
    @property
    def descriptor(self) -> TimelineTrackDescriptor: ...

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice: ...


class TimelineTrackPresentation(Protocol):
    """A workspace projection; it cannot mutate Capture or its selection."""

    def includes_provider(self, track_id: str) -> bool: ...

    def project_slice(self, track_slice: TimelineTrackSlice) -> TimelineTrackSlice | None: ...

    def empty_state_text(self) -> str: ...
