"""Resolve frozen Capture/Timeline evidence into an ordered Learning sequence."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from learning_data import (
    MediaSourceKind,
    SegmentationDraftStore,
    SegmentationSample,
    parse_source_evidence_link,
)
from project_core import ArtifactStore

from .capture_import import CAPTURE_DATASET_IMPORT_FORMAT


@dataclass(frozen=True, slots=True)
class TemporalSegmentationFrame:
    sample: SegmentationSample
    entry_id: str
    sequence_index: int
    source_frame_ordinal: int
    timeline_frame_index: int | None
    source_frame_ref: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class TemporalSegmentationSequence:
    evidence_ref: str
    evidence_digest: str
    split_group_id: str
    timeline_id: str
    timeline_revision: int
    frames: tuple[TemporalSegmentationFrame, ...]
    current_index: int

    @property
    def current(self) -> TemporalSegmentationFrame:
        return self.frames[self.current_index]


def resolve_temporal_segmentation_sequence(
    store: SegmentationDraftStore,
    artifacts: ArtifactStore,
    current_sample_id: str,
) -> TemporalSegmentationSequence | None:
    if not isinstance(store, SegmentationDraftStore):
        raise TypeError("store must be SegmentationDraftStore")
    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    current = store.get_sample(current_sample_id)
    link = parse_source_evidence_link(current.source_ref)
    if link is None:
        return None
    if current.source_kind not in {MediaSourceKind.CAPTURE, MediaSourceKind.TIMELINE}:
        return None
    if artifacts.current_digest(link.artifact_ref) != link.content_sha256:
        raise ValueError("Capture/Timeline source evidence is missing or changed")
    evidence = artifacts.load_json(link.artifact_ref)
    if (
        evidence.get("format") != CAPTURE_DATASET_IMPORT_FORMAT
        or evidence.get("dataset_id") != store.draft_id
    ):
        raise ValueError("source evidence does not describe this Learning dataset")
    raw_frames = evidence.get("frames")
    if not isinstance(raw_frames, list):
        raise ValueError("source evidence has no ordered frame list")
    current_manifest_indices = tuple(
        index
        for index, raw_frame in enumerate(raw_frames)
        if isinstance(raw_frame, Mapping)
        and raw_frame.get("entry_id") == link.entry_id
        and raw_frame.get("split_group_id") == link.split_group_id
    )
    if len(current_manifest_indices) != 1:
        raise ValueError("current sample is absent from its source evidence sequence")
    current_manifest_index = current_manifest_indices[0]
    current_range: tuple[int, int] | None = None
    current_placement = raw_frames[current_manifest_index].get("timeline_placement")
    if isinstance(current_placement, Mapping):
        current_timeline_index = current_placement.get("timeline_frame_index")
        sampling = evidence.get("sampling")
        raw_ranges = sampling.get("ranges") if isinstance(sampling, Mapping) else None
        if (
            isinstance(current_timeline_index, int)
            and not isinstance(current_timeline_index, bool)
            and isinstance(raw_ranges, list)
        ):
            matching_ranges = tuple(
                (int(value[0]), int(value[1]))
                for value in raw_ranges
                if isinstance(value, list)
                and len(value) == 2
                and type(value[0]) is int
                and type(value[1]) is int
                and value[0] <= current_timeline_index <= value[1]
            )
            if len(matching_ranges) == 1:
                current_range = matching_ranges[0]

    def belongs_to_current_segment(raw_frame: object) -> bool:
        if (
            not isinstance(raw_frame, Mapping)
            or raw_frame.get("split_group_id") != link.split_group_id
        ):
            return False
        if current_range is None:
            return True
        placement = raw_frame.get("timeline_placement")
        if not isinstance(placement, Mapping):
            return False
        frame_index = placement.get("timeline_frame_index")
        return (
            type(frame_index) is int
            and current_range[0] <= frame_index <= current_range[1]
        )

    segment_start = current_manifest_index
    while segment_start > 0 and belongs_to_current_segment(
        raw_frames[segment_start - 1]
    ):
        segment_start -= 1
    segment_end = current_manifest_index + 1
    while segment_end < len(raw_frames) and belongs_to_current_segment(
        raw_frames[segment_end]
    ):
        segment_end += 1

    samples_by_entry: dict[str, SegmentationSample] = {}
    after_ordinal = -1
    while True:
        page = store.list_samples(after_ordinal=after_ordinal, limit=500)
        if not page:
            break
        for sample in page:
            sample_link = parse_source_evidence_link(sample.source_ref)
            if (
                sample_link is not None
                and sample_link.artifact_ref == link.artifact_ref
                and sample_link.content_sha256 == link.content_sha256
                and sample_link.split_group_id == link.split_group_id
            ):
                if sample_link.entry_id in samples_by_entry:
                    raise ValueError(
                        "source evidence entry is linked to multiple samples"
                    )
                samples_by_entry[sample_link.entry_id] = sample
        after_ordinal = page[-1].ordinal
        if len(page) < 500:
            break

    resolved: list[TemporalSegmentationFrame] = []
    seen_entries: set[str] = set()
    for sequence_index in range(segment_start, segment_end):
        raw_frame = raw_frames[sequence_index]
        if not isinstance(raw_frame, Mapping):
            raise ValueError("source evidence frame must be an object")
        entry_id = str(raw_frame.get("entry_id") or "")
        if not entry_id or entry_id in seen_entries:
            raise ValueError("source evidence frame identity is invalid")
        seen_entries.add(entry_id)
        sample = samples_by_entry.get(entry_id)
        if sample is None:
            raise ValueError(
                "a frame from the source evidence is absent from the Learning draft"
            )
        source_ref = raw_frame.get("source_frame_ref")
        if not isinstance(source_ref, Mapping):
            raise ValueError("source evidence frame has no source_frame_ref")
        source_ordinal = source_ref.get("source_frame_ordinal")
        if isinstance(source_ordinal, bool) or not isinstance(source_ordinal, int):
            raise ValueError("source evidence frame ordinal is invalid")
        placement = raw_frame.get("timeline_placement")
        timeline_index = None
        if placement is not None:
            if not isinstance(placement, Mapping):
                raise ValueError("source evidence timeline placement is invalid")
            timeline_index = placement.get("timeline_frame_index")
            if isinstance(timeline_index, bool) or not isinstance(timeline_index, int):
                raise ValueError("source evidence timeline frame index is invalid")
        if (
            raw_frame.get("media_ref") != sample.artifact_ref
            or raw_frame.get("media_digest") != sample.content_sha256
            or raw_frame.get("width") != sample.width
            or raw_frame.get("height") != sample.height
        ):
            raise ValueError("source evidence frame differs from its Learning sample")
        resolved.append(
            TemporalSegmentationFrame(
                sample=sample,
                entry_id=entry_id,
                sequence_index=sequence_index,
                source_frame_ordinal=source_ordinal,
                timeline_frame_index=timeline_index,
                source_frame_ref=dict(source_ref),
            )
        )

    current_indices = tuple(
        index
        for index, frame in enumerate(resolved)
        if frame.sample.sample_id == current_sample_id
    )
    if len(current_indices) != 1:
        raise ValueError("current sample is absent from its source evidence sequence")
    timeline_revision = evidence.get("timeline_revision")
    if isinstance(timeline_revision, bool) or not isinstance(timeline_revision, int):
        raise ValueError("source evidence timeline revision is invalid")
    return TemporalSegmentationSequence(
        evidence_ref=link.artifact_ref,
        evidence_digest=link.content_sha256,
        split_group_id=link.split_group_id,
        timeline_id=str(evidence.get("timeline_id") or ""),
        timeline_revision=timeline_revision,
        frames=tuple(resolved),
        current_index=current_indices[0],
    )


__all__ = [
    "TemporalSegmentationFrame",
    "TemporalSegmentationSequence",
    "resolve_temporal_segmentation_sequence",
]
