from __future__ import annotations

from ..tracks import TimelineTrackRegistry
from ..tracks.builtin import (
    ClassificationTrack,
    ConfidenceTrack,
    DetectionTrack,
    FrameIndexTrack,
)


class BuiltinTimelinePlugin:
    plugin_id = "builtin.timeline_tracks"

    def __init__(self, metrics_source: object | None = None) -> None:
        self._providers = (
            FrameIndexTrack(),
            ConfidenceTrack(metrics_source),
            ClassificationTrack(metrics_source),
            DetectionTrack(metrics_source),
        )

    def register(self, track_registry: TimelineTrackRegistry) -> None:
        for provider in self._providers:
            track_registry.register(provider)

    def unregister(self, track_registry: TimelineTrackRegistry) -> None:
        for provider in self._providers:
            track_registry.unregister(provider.descriptor.track_id)
