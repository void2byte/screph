"""The launch range and its pre-launch description come from one resolver."""
import pytest

from screen_selector.cv.panel.sequence_run_range import (
    ORIGIN_ACTIVE_INTERVAL,
    ORIGIN_CLIP,
    ORIGIN_LIVE,
    ORIGIN_MANUAL,
    ORIGIN_TIMELINE,
    ORIGIN_WINDOW,
    hidden_frame_count,
    resolve_sequence_run_range,
)
from screen_selector.cv.timeline.frame_projection import TimelineFrameProjection


def _resolve(scope, **overrides):
    values = dict(
        scope=scope, manual_range=(10, 20), active_interval=None, clip_range=None,
        current_frame=50, maximum_frame=99, pre_roll=0, post_roll=0,
    )
    values.update(overrides)
    return resolve_sequence_run_range(**values)


def test_selected_range_names_its_actual_source():
    manual = _resolve("offline_range")
    assert (manual.origin, manual.request_start_frame, manual.request_end_frame) == (
        ORIGIN_MANUAL, 10, 20)
    # An active interval replaces the manual fields; the origin says so
    # instead of leaving a silent fallback.
    active = _resolve("offline_range", active_interval=(40, 30))
    assert (active.origin, active.start_frame, active.end_frame) == (
        ORIGIN_ACTIVE_INTERVAL, 30, 40)
    assert active.frame_count == 11


@pytest.mark.parametrize("scope,overrides,expected", [
    ("offline_timeline", {}, (ORIGIN_TIMELINE, 0, 99)),
    ("offline_clip", {"clip_range": (40, 70)}, (ORIGIN_CLIP, 40, 70)),
    ("window_preview", {}, (ORIGIN_WINDOW, 45, 55)),
    ("window_preview", {"current_frame": 2}, (ORIGIN_WINDOW, 0, 7)),
    ("window_preview", {"current_frame": 98}, (ORIGIN_WINDOW, 93, 99)),
    ("live", {}, (ORIGIN_LIVE, 10, 20)),
])
def test_derived_scopes_ignore_manual_fields_and_other_owners(scope, overrides, expected):
    # The active interval belongs to "selected range" only.
    result = _resolve(scope, active_interval=(1, 2), **overrides)
    assert (result.origin, result.request_start_frame, result.request_end_frame) == expected


def test_roll_is_clamped_and_stride_counts_frozen_frames():
    result = _resolve("offline_range", manual_range=(3, 95), pre_roll=5, post_roll=10)
    assert (result.start_frame, result.end_frame) == (3, 95)
    assert (result.request_start_frame, result.request_end_frame) == (0, 99)
    assert result.has_roll and result.frame_count == 100
    assert result.sampled_frame_count(1) == 100
    assert result.sampled_frame_count(3) == 34
    assert not _resolve("offline_range").has_roll


def test_clip_scope_requires_a_clip_under_the_playhead():
    with pytest.raises(LookupError):
        _resolve("offline_clip")


def test_view_filter_hides_frames_without_removing_them_from_the_run():
    assert hidden_frame_count(None, 0, 9) == 0
    assert hidden_frame_count(TimelineFrameProjection(100), 0, 9) == 0
    branch = TimelineFrameProjection(100, (2, 3, 50))
    assert hidden_frame_count(branch, 0, 9) == 8
    assert hidden_frame_count(branch, 60, 70) == 11
    assert hidden_frame_count(TimelineFrameProjection(100, ()), 5, 5) == 1
