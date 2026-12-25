from __future__ import annotations

from ..tracks import TimelineTrackRegistry
from ..tracks.builtin import (
    ActionSequenceTrack,
    ClassificationTrack,
    ConfidenceTrack,
    DetectionTrack,
    FrameBoundSeriesTrack,
    MediaClipTrack,
    MotionMetricTrack,
    ObjectTrackTimelineTrack,
    OpticalFlowMetricTrack,
    TemporalEventTrack,
    TemporalCoverageTrack,
    SceneBoundaryTrack,
    TemporalRuntimeDiagnosticsTrack,
    AcceptedTemporalMarkupTrack,
)


class BuiltinTimelinePlugin:
    plugin_id = "builtin.timeline_tracks"

    def __init__(self, metrics_source: object | None = None) -> None:
        self._providers = (
            MediaClipTrack(metrics_source),
            FrameBoundSeriesTrack(metrics_source),
            ActionSequenceTrack(metrics_source),
            ConfidenceTrack(metrics_source),
            ClassificationTrack(metrics_source),
            DetectionTrack(metrics_source),
            TemporalCoverageTrack(metrics_source),
            MotionMetricTrack(metrics_source),
            ObjectTrackTimelineTrack(metrics_source),
            OpticalFlowMetricTrack(metrics_source),
            TemporalEventTrack(metrics_source),
            SceneBoundaryTrack(metrics_source),
            TemporalRuntimeDiagnosticsTrack(metrics_source),
            AcceptedTemporalMarkupTrack(metrics_source),
        )

    def register(self, track_registry: TimelineTrackRegistry) -> None:
        for provider in self._providers:
            track_registry.register(provider)

    def unregister(self, track_registry: TimelineTrackRegistry) -> None:
        for provider in self._providers:
            track_registry.unregister(provider.descriptor.track_id)
