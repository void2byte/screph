from __future__ import annotations

from .base import TimelineTrackProvider
from .models import TimelineTrackContext, TimelineTrackSlice


class TimelineTrackRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, TimelineTrackProvider] = {}

    def register(self, provider: TimelineTrackProvider) -> None:
        self._providers[provider.descriptor.track_id] = provider

    def unregister(self, track_id: str) -> None:
        self._providers.pop(track_id, None)

    def build_slices(self, context: TimelineTrackContext) -> list[TimelineTrackSlice]:
        providers = sorted(
            self._providers.values(),
            key=lambda provider: (
                provider.descriptor.order,
                provider.descriptor.track_id,
            ),
        )
        return [provider.build_slice(context) for provider in providers]
