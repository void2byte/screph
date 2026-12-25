from dataclasses import replace

import pytest

from screen_selector.capture.domain.external_sources import MediaSourceSpec, normalize_media_source_specs
from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap


def _clip(spec, start, count):
    return dict(clip_id=spec.clip_id, asset_id=spec.asset_id,
                asset_revision_id=spec.asset_revision_id, start_frame=start,
                end_frame=start + count - 1, source_start_frame=spec.source_start_frame)


def test_mixed_nominal_rates_are_piecewise_and_never_original_pts():
    first = MediaSourceSpec(kind="video_file", path="first.mp4", fps=10, frame_count=2)
    second = MediaSourceSpec(kind="video_file", path="second.mp4", fps=25, frame_count=2)
    timeline = TimelineTimeMap([_clip(first, 0, 2), _clip(second, 2, 2)], [first, second])
    assert [timeline.frame_timing(index).timeline_timestamp_ns for index in range(4)] == [0, 100_000_000, 200_000_000, 240_000_000]
    assert timeline.duration_ns == 280_000_000
    assert timeline.frame_at_time(239_999_999) == 2
    assert timeline.frame_at_time(240_000_000) == 3
    assert timeline.frame_timing(2).timestamp_quality == "derived_cfr"
    assert timeline.frame_timing(2).source_pts_ns is None


def test_trimmed_reordered_vfr_preserves_source_pts_and_uses_retained_span():
    timing = MediaTimeMap((5_000, 15_000, 45_000, 65_000), (10_000, 10_000, 20_000, 25_000))
    source = MediaSourceSpec(kind="video_file", path="vfr.mkv", frame_count=4, fps=100,
                             frame_timing=timing)
    later = replace(source, clip_id="later", source_start_frame=2, segment_frame_count=2)
    earlier = replace(source, clip_id="earlier", source_start_frame=0, segment_frame_count=2)
    timeline = TimelineTimeMap([_clip(later, 0, 2), _clip(earlier, 2, 2)], [later, earlier])
    frames = [timeline.frame_timing(index) for index in range(4)]
    assert [frame.source_pts_ns for frame in frames] == [45_000, 65_000, 5_000, 15_000]
    assert [frame.timeline_timestamp_ns for frame in frames] == [0, 20_000, 45_000, 55_000]
    assert frames[3].duration_ns == 30_000  # Source's next PTS, independent of nominal rate.
    assert frames[3].source_duration_ns == 10_000  # Raw decoder metadata is preserved.
    assert timeline.duration_ns == 85_000
    assert timeline.frame_at_time(44_999) == 1
    assert timeline.frame_at_time(45_000) == 2


def test_untimed_clip_does_not_invent_elapsed_time_for_later_video():
    image = MediaSourceSpec(kind="image_file", path="image.png", frame_count=1)
    video = MediaSourceSpec(kind="video_file", path="video.mp4", fps=25, frame_count=2)
    timeline = TimelineTimeMap([_clip(image, 0, 1), _clip(video, 1, 2)], [image, video])
    assert timeline.duration_ns is None
    assert timeline.frame_timing(0).timestamp_quality == "unknown"
    assert timeline.frame_timing(1).timeline_timestamp_ns is None
    assert timeline.frame_timing(1).duration_ns == 40_000_000
    with pytest.raises(LookupError):
        timeline.frame_at_time(0)


def test_map_roundtrip_is_portable_and_spec_keeps_full_source_ordinals():
    timing = MediaTimeMap((-500, 20, 1000), (520, None, 100), 100, 200)
    spec = MediaSourceSpec(kind="video_file", path="vfr.mkv", frame_count=3,
                          frame_timing=timing, source_start_frame=1, segment_frame_count=2)
    restored = normalize_media_source_specs([spec.to_dict()])[0]
    assert restored == spec
    assert restored.frame_timing.pts_ns == (-500, 20, 1000)
    assert restored.frame_timing.source_modified_ns == 200


@pytest.mark.parametrize("payload", [
    {}, {"encoding": "i64le-zlib-base64-v1", "frame_count": 0, "data": ""},
    {"encoding": "i64le-zlib-base64-v1", "frame_count": 1, "data": "malformed!"},
    {"encoding": "i64le-zlib-base64-v1", "frame_count": 1, "data": "eJwDAAAAAAE="},
])
def test_malformed_or_partial_maps_rejected(payload):
    with pytest.raises(ValueError):
        MediaTimeMap.from_dict(payload)


def test_nonmonotonic_or_mismatched_timing_rejected():
    with pytest.raises(ValueError):
        MediaTimeMap((20, 20), (10, 10))
    with pytest.raises(ValueError):
        MediaSourceSpec(kind="video_file", path="x.mp4", frame_count=3,
                        frame_timing=MediaTimeMap((0, 10), (10, 10)))


def test_unknown_final_duration_remains_unknown():
    spec = MediaSourceSpec(kind="video_file", path="x.mp4", fps=25, frame_count=2,
                          frame_timing=MediaTimeMap((0, 70_000_000), (None, None)))
    timeline = TimelineTimeMap([_clip(spec, 0, 2)], [spec])
    assert timeline.frame_timing(0).duration_ns == 70_000_000
    assert timeline.frame_timing(1).duration_ns is None
    assert timeline.duration_ns is None


def test_exact_source_clock_after_nominal_clip_keeps_timeline_estimate_explicit():
    nominal = MediaSourceSpec(kind="video_file", path="first.mp4", fps=25, frame_count=1)
    exact = MediaSourceSpec(kind="video_file", path="vfr.mkv", frame_count=1,
                           frame_timing=MediaTimeMap((800_000_000,), (50_000_000,)))
    timeline = TimelineTimeMap([_clip(nominal, 0, 1), _clip(exact, 1, 1)], [nominal, exact])
    timing = timeline.frame_timing(1)
    assert timing.timeline_timestamp_ns == 40_000_000
    assert timing.source_pts_ns == 800_000_000
    assert timing.timestamp_quality == "derived_cfr"
