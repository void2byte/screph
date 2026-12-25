from screen_selector.capture.application.timeline_edit_planner import (
    TimelineDeleteRange,
    build_timeline_delete_plan,
    normalize_timeline_delete_ranges,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_VIDEO_FILE,
)


def test_normalize_timeline_delete_ranges_merges_overlaps():
    ranges = normalize_timeline_delete_ranges([(8, 5), (6, 10), (-2, 1), (20, 20)])

    assert ranges == (
        TimelineDeleteRange(0, 1),
        TimelineDeleteRange(5, 10),
        TimelineDeleteRange(20, 20),
    )


def test_timeline_delete_plan_maps_global_ranges_to_video_local_ranges():
    clips = [
        {
            "clip_id": "media_clip_000000",
            "asset_id": "media_asset:image:first",
            "source_kind": SOURCE_KIND_IMAGE_FILE,
            "source_path": "first.png",
            "start_frame": 0,
            "end_frame": 0,
            "source_start_frame": 0,
        },
        {
            "clip_id": "media_clip_000001",
            "asset_id": "media_asset:video:clip",
            "source_kind": SOURCE_KIND_VIDEO_FILE,
            "source_path": "clip.mp4",
            "start_frame": 1,
            "end_frame": 10,
            "source_start_frame": 40,
        },
    ]

    plan = build_timeline_delete_plan([(0, 2), (5, 7), (9, 12)], clips)

    assert plan.deleted_frame_count == 8
    assert plan.requires_video_cut is True
    assert len(plan.video_sources) == 1
    video_plan = plan.video_sources[0]
    assert video_plan.source_path == "clip.mp4"
    assert video_plan.local_ranges == (
        TimelineDeleteRange(40, 41),
        TimelineDeleteRange(44, 46),
        TimelineDeleteRange(48, 49),
    )
    assert video_plan.global_ranges == (
        TimelineDeleteRange(1, 2),
        TimelineDeleteRange(5, 7),
        TimelineDeleteRange(9, 10),
    )
    assert plan.video_segments == tuple(video_plan.segments)
    assert [segment.source_path for segment in plan.non_video_segments] == ["first.png"]
    assert plan.requires_non_video_delete is True


def test_timeline_delete_plan_groups_multiple_clips_of_same_video_source():
    clips = [
        {
            "clip_id": "media_clip_000000",
            "asset_id": "media_asset:video:clip",
            "source_kind": SOURCE_KIND_VIDEO_FILE,
            "source_path": "clip.mp4",
            "start_frame": 0,
            "end_frame": 4,
            "source_start_frame": 10,
        },
        {
            "clip_id": "media_clip_000001",
            "asset_id": "media_asset:video:clip",
            "source_kind": SOURCE_KIND_VIDEO_FILE,
            "source_path": "clip.mp4",
            "start_frame": 5,
            "end_frame": 9,
            "source_start_frame": 20,
        },
    ]

    plan = build_timeline_delete_plan([(2, 6)], clips)

    assert len(plan.video_sources) == 1
    assert plan.video_sources[0].local_ranges == (
        TimelineDeleteRange(12, 14),
        TimelineDeleteRange(20, 21),
    )
