from __future__ import annotations

from typing import Any, Mapping

from ..selection.models import TimelineSelectionSnapshot
from ..selection.persistence import (
    TIMELINE_SELECTION_SCHEMA_VERSION,
    TIMELINE_SELECTION_STORAGE_VERSION,
    selection_manifest_to_dict,
    snapshot_from_mapping,
    snapshot_to_dict,
)
from .otio_like_models import (
    OtioLikeClip,
    OtioLikeMarker,
    OtioLikeTimeRange,
    OtioLikeTimeline,
    OtioLikeTrack,
)
from .otio_like_serialization import (
    otio_like_timeline_from_dict,
    otio_like_timeline_to_dict,
)
from .schemas import (
    MARKER_COLOR_ACTIVE,
    TIMELINE_METADATA_KEYS,
    TRACK_KIND_SELECTION_INTERVALS,
    TRACK_KIND_SELECTION_MARKERS,
)


_CLIP_METADATA_KEYS = frozenset(
    {
        "selection_id",
        "source",
        "label",
        "tags",
        "note",
        "split",
        "is_active",
        "dataset_entry",
    }
)


def selection_snapshot_to_otio_like(
    snapshot: TimelineSelectionSnapshot,
    context: Mapping[str, Any] | None = None,
) -> OtioLikeTimeline:
    return selection_manifest_to_otio_like(
        selection_manifest_to_dict(snapshot, context=context)
    )


def selection_snapshot_to_otio_like_dict(
    snapshot: TimelineSelectionSnapshot,
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return otio_like_timeline_to_dict(
        selection_snapshot_to_otio_like(snapshot, context=context)
    )


def selection_manifest_to_otio_like(
    manifest: Mapping[str, Any],
) -> OtioLikeTimeline:
    context = _mapping(manifest.get("context"))
    provenance = _mapping(manifest.get("provenance"))
    timeline_selection = _mapping(manifest.get("timeline_selection"))
    dataset_summary = _mapping(manifest.get("dataset_summary"))
    assets = [
        dict(item)
        for item in manifest.get("assets", [])
        if isinstance(item, Mapping)
    ]

    frame_rate = _float(
        provenance.get("frame_rate", context.get("frame_rate", 0.0)),
        default=0.0,
    )
    frame_count = _int(
        provenance.get("frame_count", context.get("frame_count", 0)),
        default=0,
    )
    current_frame = _int(
        provenance.get("current_frame", context.get("current_frame", 0)),
        default=0,
    )

    snapshot = snapshot_from_mapping(timeline_selection)
    dataset_entry_by_selection_id = {
        str(entry.get("selection_id") or ""): entry
        for entry in manifest.get("dataset_entries", [])
        if isinstance(entry, Mapping)
    }

    clips = []
    for index, selection in enumerate(snapshot.selections, start=1):
        interval = selection.interval
        if interval is None:
            continue
        start_frame = interval.normalized_start_frame
        end_frame = interval.normalized_end_frame
        selection_id = str(selection.selection_id or f"selection_{index:03d}")
        dataset_entry = dataset_entry_by_selection_id.get(selection_id, {})
        split = str(dataset_entry.get("split") or _infer_dataset_split(selection.tags))
        metadata = {
            "selection_id": selection.selection_id,
            "source": selection.source,
            "label": selection.label,
            "tags": list(selection.tags),
            "note": selection.note,
            "split": split,
            "is_active": (
                snapshot.active is not None
                and snapshot.active.selection_id == selection.selection_id
            ),
        }
        if dataset_entry:
            metadata["dataset_entry"] = dict(dataset_entry)
        clips.append(
            OtioLikeClip(
                clip_id=selection_id,
                name=str(selection.label or selection_id),
                source_range=OtioLikeTimeRange(
                    start_frame=start_frame,
                    duration_frames=max(1, end_frame - start_frame + 1),
                ),
                metadata=metadata,
            )
        )

    markers = []
    active = snapshot.active
    if active is not None and active.interval is not None:
        markers.append(
            OtioLikeMarker(
                marker_id=f"active:{active.selection_id or 'selection'}",
                name=str(active.label or "Active Selection"),
                start_frame=active.interval.normalized_start_frame,
                end_frame=active.interval.normalized_end_frame,
                color=MARKER_COLOR_ACTIVE,
                metadata={
                    "selection_id": active.selection_id,
                    "is_active": True,
                },
            )
        )

    tracks = [
        OtioLikeTrack(
            track_id=TRACK_KIND_SELECTION_INTERVALS,
            name="Selection Intervals",
            kind=TRACK_KIND_SELECTION_INTERVALS,
            clips=tuple(clips),
        )
    ]
    if markers:
        tracks.append(
            OtioLikeTrack(
                track_id=TRACK_KIND_SELECTION_MARKERS,
                name="Selection Markers",
                kind=TRACK_KIND_SELECTION_MARKERS,
                markers=tuple(markers),
            )
        )

    return OtioLikeTimeline(
        timeline_id="timeline_selection",
        name="Timeline Selection",
        frame_rate=frame_rate,
        frame_count=frame_count,
        tracks=tuple(tracks),
        metadata={
            "created_at": str(manifest.get("created_at") or ""),
            "implementation": str(
                provenance.get("implementation") or context.get("implementation") or ""
            ),
            "source_type": str(
                provenance.get("source_type") or context.get("source_type") or ""
            ),
            "current_frame": current_frame,
            "dataset_summary": dict(dataset_summary),
            "assets": assets,
            "context": dict(context),
            "provenance": dict(provenance),
        },
    )


def selection_manifest_to_otio_like_dict(
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    return otio_like_timeline_to_dict(selection_manifest_to_otio_like(manifest))


def otio_like_to_selection_manifest(
    timeline: OtioLikeTimeline,
) -> dict[str, Any]:
    return _selection_manifest_from_otio_like_timeline(timeline)


def otio_like_dict_to_selection_manifest(
    data: Mapping[str, Any],
) -> dict[str, Any]:
    return _selection_manifest_from_otio_like_timeline(
        otio_like_timeline_from_dict(data)
    )


def _selection_manifest_from_otio_like_timeline(
    timeline: OtioLikeTimeline,
) -> dict[str, Any]:
    interval_track = next(
        (track for track in timeline.tracks if track.kind == TRACK_KIND_SELECTION_INTERVALS),
        None,
    )
    marker_track = next(
        (track for track in timeline.tracks if track.kind == TRACK_KIND_SELECTION_MARKERS),
        None,
    )

    context = _dict_from_mapping(timeline.metadata.get("context"))
    context.setdefault("frame_rate", timeline.frame_rate)
    context.setdefault("frame_count", timeline.frame_count)
    context.setdefault("current_frame", timeline.metadata.get("current_frame", 0))
    context.setdefault("implementation", timeline.metadata.get("implementation", ""))
    context.setdefault("source_type", timeline.metadata.get("source_type", ""))
    extra_metadata = _timeline_extra_metadata(timeline)
    if extra_metadata:
        context["otio_like_metadata"] = extra_metadata
    extra_tracks = [
        _track_to_dict(track)
        for track in timeline.tracks
        if track.kind
        not in {TRACK_KIND_SELECTION_INTERVALS, TRACK_KIND_SELECTION_MARKERS}
    ]
    if extra_tracks:
        context["otio_like_extra_tracks"] = extra_tracks

    provenance = _dict_from_mapping(timeline.metadata.get("provenance"))
    provenance.setdefault("producer", "Screph")
    provenance.setdefault("module", "cv.timeline.otio_like_manifest")
    provenance["frame_rate"] = float(timeline.frame_rate)
    provenance["frame_count"] = int(timeline.frame_count)
    provenance["current_frame"] = _int(
        timeline.metadata.get("current_frame", 0),
        default=0,
    )
    provenance["implementation"] = str(
        timeline.metadata.get("implementation")
        or provenance.get("implementation")
        or context.get("implementation")
        or ""
    )
    provenance["source_type"] = str(
        timeline.metadata.get("source_type")
        or provenance.get("source_type")
        or context.get("source_type")
        or ""
    )

    selections = []
    dataset_entries = []
    active_selection_id = ""
    selection_ids = set()
    if interval_track is not None:
        for index, clip in enumerate(interval_track.clips, start=1):
            start_frame = int(clip.source_range.start_frame)
            duration = max(1, int(clip.source_range.duration_frames))
            end_frame = start_frame + duration - 1
            metadata = dict(clip.metadata)
            selection_id = str(
                metadata.get("selection_id")
                or clip.clip_id
                or f"selection_{index:03d}"
            )
            label = str(metadata.get("label") or clip.name or "")
            tags = [
                str(tag).strip()
                for tag in metadata.get("tags", [])
                if str(tag).strip()
            ]
            note = str(metadata.get("note") or "")
            source = str(metadata.get("source") or "timeline")
            split = str(metadata.get("split") or _infer_dataset_split(tuple(tags)))
            selection_ids.add(selection_id)
            clip_extra_metadata = {
                str(key): value
                for key, value in metadata.items()
                if key not in _CLIP_METADATA_KEYS
            }
            selection = {
                "selection_id": selection_id,
                "source": source,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "coordinate_contract": _timeline_frame_coordinate_contract(
                    frame_rate=timeline.frame_rate,
                    frame_count=timeline.frame_count,
                    source_type=context.get("source_type", ""),
                ),
                "label": label,
                "tags": tags,
                "note": note,
            }
            if clip_extra_metadata:
                selection["otio_like_metadata"] = clip_extra_metadata
            selections.append(selection)
            dataset_entry = _dict_from_mapping(metadata.get("dataset_entry"))
            dataset_entry.update(
                {
                    "sample_id": selection_id or f"selection_{index:03d}",
                    "selection_id": selection_id,
                    "start_frame": start_frame,
                    "end_frame": end_frame,
                    "frame_span": duration,
                    "coordinate_contract": _timeline_frame_coordinate_contract(
                        frame_rate=timeline.frame_rate,
                        frame_count=timeline.frame_count,
                        source_type=context.get("source_type", ""),
                    ),
                    "label": label,
                    "tags": tags,
                    "note": note,
                    "split": split,
                    "is_active": bool(metadata.get("is_active")),
                }
            )
            if clip_extra_metadata:
                dataset_entry["otio_like_metadata"] = clip_extra_metadata
            dataset_entries.append(dataset_entry)
            if not active_selection_id and metadata.get("is_active"):
                active_selection_id = selection_id

    marker_active_selection_id = _active_selection_id_from_markers(
        marker_track,
        selection_ids,
    )
    if marker_active_selection_id:
        active_selection_id = marker_active_selection_id

    return {
        "manifest_type": "timeline_selection_manifest",
        "json_role": "timeline_selection_manifest",
        "schema_version": TIMELINE_SELECTION_STORAGE_VERSION,
        "schema_version_semver": TIMELINE_SELECTION_SCHEMA_VERSION,
        "producer": "Screph",
        "created_at": str(timeline.metadata.get("created_at") or ""),
        "timeline_selection": {
            "json_role": "timeline_selection_snapshot",
            "schema_version": TIMELINE_SELECTION_STORAGE_VERSION,
            "schema_version_semver": TIMELINE_SELECTION_SCHEMA_VERSION,
            "producer": "Screph",
            "coordinate_contract": _timeline_frame_coordinate_contract(
                frame_rate=timeline.frame_rate,
                frame_count=timeline.frame_count,
                source_type=context.get("source_type", ""),
            ),
            "active_selection_id": active_selection_id,
            "selections": selections,
        },
        "context": context,
        "coordinate_contract": _timeline_frame_coordinate_contract(
            frame_rate=timeline.frame_rate,
            frame_count=timeline.frame_count,
            source_type=context.get("source_type", ""),
        ),
        "assets": _asset_entries(timeline.metadata.get("assets")),
        "provenance": provenance,
        "dataset_entries": dataset_entries,
        "dataset_summary": _dict_from_mapping(timeline.metadata.get("dataset_summary")),
    }


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _dict_from_mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _int(value: object, *, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: object, *, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _infer_dataset_split(tags: tuple[str, ...]) -> str:
    normalized_tags = {str(tag).strip().lower() for tag in tags if str(tag).strip()}
    if "train" in normalized_tags:
        return "train"
    if {"val", "valid", "validation"} & normalized_tags:
        return "val"
    if "test" in normalized_tags:
        return "test"
    return "unspecified"


def _timeline_frame_coordinate_contract(
    *,
    frame_rate: object,
    frame_count: object,
    source_type: object = "",
) -> dict[str, Any]:
    contract: dict[str, Any] = {
        "space": "capture_timeline_frame_index",
        "units": "frame",
        "origin": "zero_based",
        "fps": _float(frame_rate, default=0.0),
        "frame_count": _int(frame_count, default=0),
    }
    normalized_source_type = str(source_type or "").strip()
    if normalized_source_type:
        contract["source_type"] = normalized_source_type
    return contract


def _timeline_extra_metadata(timeline: OtioLikeTimeline) -> dict[str, Any]:
    ignored_keys = set(TIMELINE_METADATA_KEYS) | {"assets"}
    return {
        str(key): value
        for key, value in timeline.metadata.items()
        if key not in ignored_keys
    }


def _asset_entries(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _active_selection_id_from_markers(
    marker_track: OtioLikeTrack | None,
    selection_ids: set[str],
) -> str:
    if marker_track is None:
        return ""
    for marker in marker_track.markers:
        if marker.metadata.get("is_active") is False:
            continue
        marker_selection_id = str(marker.metadata.get("selection_id") or "").strip()
        if marker_selection_id and marker_selection_id in selection_ids:
            return marker_selection_id
    return ""


def _track_to_dict(track: OtioLikeTrack) -> dict[str, Any]:
    return {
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
