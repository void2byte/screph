from __future__ import annotations

from typing import Any, Mapping

from .otio_like_models import (
    OtioLikeClip,
    OtioLikeMarker,
    OtioLikeTimeRange,
    OtioLikeTimeline,
    OtioLikeTrack,
)
from .schemas import OTIO_LIKE_SCHEMA_VERSION, OTIO_LIKE_TYPE

OTIO_LIKE_SCHEMA_VERSION_SEMVER = "0.1.0"
PRODUCER = "Screph"


def otio_like_timeline_to_dict(timeline: OtioLikeTimeline) -> dict[str, Any]:
    return {
        "json_role": "timeline_selection_otio_like_export",
        "otio_like_type": OTIO_LIKE_TYPE,
        "schema_version": OTIO_LIKE_SCHEMA_VERSION,
        "schema_version_semver": OTIO_LIKE_SCHEMA_VERSION_SEMVER,
        "producer": PRODUCER,
        "timeline_id": timeline.timeline_id,
        "name": timeline.name,
        "frame_rate": float(timeline.frame_rate),
        "frame_count": int(timeline.frame_count),
        "coordinate_contract": _timeline_frame_coordinate_contract(timeline),
        "metadata": dict(timeline.metadata),
        "tracks": [
            {
                "track_id": track.track_id,
                "name": track.name,
                "kind": track.kind,
                "metadata": dict(track.metadata),
                "clips": [
                    {
                        "clip_id": clip.clip_id,
                        "name": clip.name,
                        "source_range": {
                            "start_frame": int(clip.source_range.start_frame),
                            "duration_frames": int(clip.source_range.duration_frames),
                        },
                        "metadata": dict(clip.metadata),
                    }
                    for clip in track.clips
                ],
                "markers": [
                    {
                        "marker_id": marker.marker_id,
                        "name": marker.name,
                        "start_frame": int(marker.start_frame),
                        "end_frame": int(marker.end_frame),
                        "color": marker.color,
                        "metadata": dict(marker.metadata),
                    }
                    for marker in track.markers
                ],
            }
            for track in timeline.tracks
        ],
    }


def otio_like_timeline_from_dict(data: Mapping[str, Any] | None) -> OtioLikeTimeline:
    if not isinstance(data, Mapping):
        return OtioLikeTimeline(
            timeline_id="timeline",
            name="Timeline Selection",
            frame_rate=0.0,
            frame_count=0,
            tracks=(),
        )

    raw_tracks = data.get("tracks")
    tracks: list[OtioLikeTrack] = []
    if isinstance(raw_tracks, list):
        for raw_track in raw_tracks:
            if not isinstance(raw_track, Mapping):
                continue
            clips = []
            raw_clips = raw_track.get("clips")
            if isinstance(raw_clips, list):
                for raw_clip in raw_clips:
                    if not isinstance(raw_clip, Mapping):
                        continue
                    source_range = raw_clip.get("source_range")
                    if not isinstance(source_range, Mapping):
                        continue
                    try:
                        start_frame = int(source_range.get("start_frame", 0))
                        duration_frames = int(source_range.get("duration_frames", 0))
                    except (TypeError, ValueError):
                        continue
                    clips.append(
                        OtioLikeClip(
                            clip_id=str(raw_clip.get("clip_id") or ""),
                            name=str(raw_clip.get("name") or ""),
                            source_range=OtioLikeTimeRange(
                                start_frame=start_frame,
                                duration_frames=max(0, duration_frames),
                            ),
                            metadata=_mapping_to_dict(raw_clip.get("metadata")),
                        )
                    )

            markers = []
            raw_markers = raw_track.get("markers")
            if isinstance(raw_markers, list):
                for raw_marker in raw_markers:
                    if not isinstance(raw_marker, Mapping):
                        continue
                    try:
                        start_frame = int(raw_marker.get("start_frame", 0))
                        end_frame = int(raw_marker.get("end_frame", 0))
                    except (TypeError, ValueError):
                        continue
                    markers.append(
                        OtioLikeMarker(
                            marker_id=str(raw_marker.get("marker_id") or ""),
                            name=str(raw_marker.get("name") or ""),
                            start_frame=start_frame,
                            end_frame=end_frame,
                            color=str(raw_marker.get("color") or "RED"),
                            metadata=_mapping_to_dict(raw_marker.get("metadata")),
                        )
                    )

            tracks.append(
                OtioLikeTrack(
                    track_id=str(raw_track.get("track_id") or ""),
                    name=str(raw_track.get("name") or ""),
                    kind=str(raw_track.get("kind") or ""),
                    clips=tuple(clips),
                    markers=tuple(markers),
                    metadata=_mapping_to_dict(raw_track.get("metadata")),
                )
            )

    try:
        frame_rate = float(data.get("frame_rate") or 0.0)
    except (TypeError, ValueError):
        frame_rate = 0.0
    try:
        frame_count = int(data.get("frame_count") or 0)
    except (TypeError, ValueError):
        frame_count = 0

    return OtioLikeTimeline(
        timeline_id=str(data.get("timeline_id") or "timeline"),
        name=str(data.get("name") or "Timeline Selection"),
        frame_rate=frame_rate,
        frame_count=frame_count,
        tracks=tuple(tracks),
        metadata=_mapping_to_dict(data.get("metadata")),
    )


def _timeline_frame_coordinate_contract(timeline: OtioLikeTimeline) -> dict[str, Any]:
    return {
        "space": "capture_timeline_frame_index",
        "units": "frame",
        "origin": "zero_based",
        "fps": float(timeline.frame_rate),
        "frame_count": int(timeline.frame_count),
    }


def _mapping_to_dict(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}
