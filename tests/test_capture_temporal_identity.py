from __future__ import annotations

from PySide6.QtGui import QColor, QImage

from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    MediaSourceSpec,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelineMappingService,
)


def _clip(
    spec: MediaSourceSpec,
    *,
    start_frame: int,
    source_start_frame: int,
    frame_count: int,
) -> dict[str, object]:
    return {
        "clip_id": spec.clip_id,
        "asset_id": spec.asset_id,
        "asset_revision_id": spec.asset_revision_id,
        "start_frame": start_frame,
        "end_frame": start_frame + frame_count - 1,
        "source_start_frame": source_start_frame,
        "frame_count": frame_count,
    }


def test_media_source_identity_roundtrip_is_not_derived_from_path():
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="C:/media/clip.mp4")

    [restored] = normalize_media_source_specs(serialize_media_source_specs([spec]))

    assert restored.asset_id == spec.asset_id
    assert restored.asset_revision_id == spec.asset_revision_id
    assert restored.clip_id == spec.clip_id
    assert restored.asset_id.startswith("asset_")
    assert restored.asset_revision_id.startswith("asset_revision_")
    assert restored.clip_id.startswith("clip_")
    assert "clip.mp4" not in restored.asset_id


def test_mapping_service_resolves_source_and_timeline_coordinates():
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="C:/media/clip.mp4")
    service = TimelineMappingService(
        timeline_id="timeline_test",
        timeline_revision=4,
        clips=[
            _clip(
                spec,
                start_frame=10,
                source_start_frame=30,
                frame_count=5,
            )
        ],
    )

    placement = service.resolve_placement(12)

    assert placement.timeline_id == "timeline_test"
    assert placement.timeline_revision == 4
    assert placement.clip_id == spec.clip_id
    assert placement.source_frame_ref.source_frame_ordinal == 32
    assert service.project_source_ref(placement.source_frame_ref) == (placement,)


def test_mapping_service_returns_every_duplicate_placement_for_source_frame():
    first = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="C:/media/clip.mp4")
    second = MediaSourceSpec(
        kind=first.kind,
        path=first.path,
        asset_id=first.asset_id,
        asset_revision_id=first.asset_revision_id,
    )
    service = TimelineMappingService(
        timeline_id="timeline_duplicate",
        timeline_revision=7,
        clips=[
            _clip(first, start_frame=0, source_start_frame=5, frame_count=3),
            _clip(second, start_frame=20, source_start_frame=5, frame_count=3),
        ],
    )
    source_ref = SourceFrameRef(
        asset_id=first.asset_id,
        asset_revision_id=first.asset_revision_id,
        source_frame_ordinal=6,
    )

    placements = service.project_source_ref(source_ref)

    assert [placement.timeline_frame_index for placement in placements] == [1, 21]
    assert [placement.clip_id for placement in placements] == [
        first.clip_id,
        second.clip_id,
    ]


def test_source_index_matches_sparse_join_on_reordered_cuts_repeats_gaps_and_half_open_ranges():
    spec = MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="C:/media/clip.mp4")
    clips = [_clip(spec, start_frame=20 * i, source_start_frame=first, frame_count=count)
             for i, (first, count) in enumerate([(9, 3), (2, 4), (7, 4), (5, 4), (2, 4), (15, 2), (17, 1)])]
    service = TimelineMappingService(timeline_id="index", timeline_revision=1, clips=clips)
    for ordinal in range(20):
        ref = SourceFrameRef(spec.asset_id, spec.asset_revision_id, ordinal)
        placements = service.project_source_ref(ref)
        assert tuple(service.iter_source_placements(ref)) == placements
        for start, stop in ((0, 0), (1, 21), (21, 21), (19, 84), (84, 105), (101, 200)):
            assert tuple(service.iter_source_placements(ref, start=start, stop=stop)) == tuple(
                row for row in placements if start <= row.timeline_frame_index < stop)


def test_source_frame_ref_rejects_runtime_or_incomplete_identity():
    try:
        SourceFrameRef(
            asset_id="",
            asset_revision_id="asset_revision_test",
            source_frame_ordinal=0,
        )
    except ValueError as exc:
        assert "asset_id" in str(exc)
    else:
        raise AssertionError("SourceFrameRef accepted an empty durable asset id.")


def test_frame_manager_split_retires_parent_clip_and_bumps_timeline_revision(
    tmp_path,
    qapp,
):
    frame_paths = []
    for index in range(3):
        path = tmp_path / f"frame_{index:04d}.png"
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(QColor(index * 30, 10, 20))
        assert image.save(str(path))
        frame_paths.append(str(path))
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(tmp_path),
        resolved_frame_paths=tuple(frame_paths),
    )
    manager = FrameManager()
    revision_events = []
    manager.timeline_revision_changed.connect(revision_events.append)

    assert manager.set_external_media_sources([spec], 32, True, 0.8) is True
    initial_revision = manager.timeline_revision
    [initial_clip] = manager.get_timeline_media_clips()

    assert manager.delete_frame_ranges([(1, 1)]) == 1

    clips = manager.get_timeline_media_clips()
    assert manager.timeline_revision == initial_revision + 1
    assert revision_events
    assert revision_events[-1]["timeline_revision"] == manager.timeline_revision
    assert revision_events[-1]["reason"] == "delete_external_frame_ranges"
    assert len(clips) == 2
    assert all(clip["clip_id"] != initial_clip["clip_id"] for clip in clips)
    assert all(
        clip["derived_from_clip_id"] == initial_clip["clip_id"] for clip in clips
    )
    assert len({clip["clip_id"] for clip in clips}) == 2
    assert {clip["asset_id"] for clip in clips} == {initial_clip["asset_id"]}
    assert {clip["asset_revision_id"] for clip in clips} == {
        initial_clip["asset_revision_id"]
    }
