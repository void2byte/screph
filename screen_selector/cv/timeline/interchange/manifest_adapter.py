from __future__ import annotations

from typing import Any, Mapping

from ..selection.models import TimelineSelectionSnapshot
from ..selection.persistence import (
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
    TRACK_KIND_SELECTION_INTERVALS,
    TRACK_KIND_SELECTION_MARKERS,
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

    active_selection_id = ""
    if marker_track is not None:
        for marker in marker_track.markers:
            marker_selection_id = str(marker.metadata.get("selection_id") or "").strip()
            if marker_selection_id:
                active_selection_id = marker_selection_id
                break

    selections = []
    dataset_entries = []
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
            selection = {
                "selection_id": selection_id,
                "source": source,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "label": label,
                "tags": tags,
                "note": note,
            }
            selections.append(selection)
            dataset_entries.append(
                {
                    "sample_id": selection_id or f"selection_{index:03d}",
                    "selection_id": selection_id,
                    "start_frame": start_frame,
                    "end_frame": end_frame,
                    "frame_span": duration,
                    "label": label,
                    "tags": tags,
                    "note": note,
                    "split": split,
                    "is_active": bool(metadata.get("is_active")),
                }
            )
            if not active_selection_id and metadata.get("is_active"):
                active_selection_id = selection_id

    context = dict(timeline.metadata.get("context") or {})
    context.setdefault("frame_rate", timeline.frame_rate)
    context.setdefault("frame_count", timeline.frame_count)
    context.setdefault("current_frame", timeline.metadata.get("current_frame", 0))
    context.setdefault("implementation", timeline.metadata.get("implementation", ""))
    context.setdefault("source_type", timeline.metadata.get("source_type", ""))

    provenance = dict(timeline.metadata.get("provenance") or {})
    provenance.setdefault("producer", "cv.timeline.otio_like_manifest")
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

    return {
        "manifest_type": "timeline_selection_manifest",
        "schema_version": 1,
        "created_at": str(timeline.metadata.get("created_at") or ""),
        "timeline_selection": {
            "schema_version": 1,
            "active_selection_id": active_selection_id,
            "selections": selections,
        },
        "context": context,
        "provenance": provenance,
        "dataset_entries": dataset_entries,
        "dataset_summary": dict(timeline.metadata.get("dataset_summary") or {}),
    }


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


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
