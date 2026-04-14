from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import TimelineTrackContext, TimelineTrackDescriptor, TimelineTrackSlice


@runtime_checkable
class TimelineTrackProvider(Protocol):
    @property
    def descriptor(self) -> TimelineTrackDescriptor: ...

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice: ...
