from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, QRectF

from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap
from screen_selector.cv.timeline.navigation_strip import TimelineNavigationStrip
from screen_selector.cv.timeline.time_projection import (
    boundary_for_time_ratio, frame_for_time_ratio, frame_ratio_for_time_map,
)
from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
from screen_selector.cv.timeline.tracks.builtin.media_clip_track import MediaClipTrack
from screen_selector.cv.timeline.tracks.models import TimelineTrackContext


def _mixed_time_map():
    specs = [SimpleNamespace(clip_id="slow", asset_id="a", asset_revision_id="r1", kind="video_file", fps=2,
                            frame_timing=MediaTimeMap((0, 500_000_000), (500_000_000, 500_000_000))),
             SimpleNamespace(clip_id="fast", asset_id="b", asset_revision_id="r2", kind="video_file", fps=4,
                            frame_timing=MediaTimeMap((0, 100_000_000, 500_000_000),
                                                     (100_000_000, 400_000_000, 500_000_000)))]
    clips = [dict(clip_id="slow", asset_id="a", asset_revision_id="r1", start_frame=0, end_frame=1),
             dict(clip_id="fast", asset_id="b", asset_revision_id="r2", start_frame=2, end_frame=4)]
    return TimelineTimeMap(clips, specs)


def test_mixed_fps_and_vfr_use_equal_time_widths_and_shared_clip_boundaries(qtbot):
    time_map = _mixed_time_map()
    # A frame owns the cell between its own boundary and the next one.
    edges = (0, .25, .5, .55, .75, 1)
    for frame, edge in enumerate(edges):
        assert frame_ratio_for_time_map(time_map, 0, 4, frame, edge=True) == pytest.approx(edge)
    for frame, (left, right) in enumerate(zip(edges, edges[1:])):
        assert frame_ratio_for_time_map(time_map, 0, 4, frame) == pytest.approx((left + right) / 2)
        assert frame_for_time_ratio(time_map, 0, 4, left) == frame
        assert frame_for_time_ratio(time_map, 0, 4, right - 1e-6) == frame
        assert boundary_for_time_ratio(time_map, 0, 4, left + (right - left) * .4) == frame
        assert boundary_for_time_ratio(time_map, 0, 4, left + (right - left) * .6) == frame + 1
    canvas, layer = TimelineNavigationStrip(), TimelineTrackLayer()
    qtbot.addWidget(canvas)
    qtbot.addWidget(layer)
    canvas.resize(500, 60)
    canvas.set_frame_count(5)
    canvas.set_time_map(time_map)
    canvas.set_visible_range(0, 4)
    layer.set_time_map(time_map)
    layer.set_visible_range(0, 4)
    rect = canvas._timeline_rect()
    for frame in range(5):
        x = canvas._x_from_frame(frame)
        assert layer._frame_to_x(frame, rect) == pytest.approx(x)
        assert canvas._frame_from_x(x) == frame
        cell = canvas.frame_marker_rect(frame)
        assert cell.left() == pytest.approx(canvas._edge_x(frame))
        assert cell.right() == pytest.approx(canvas._edge_x(frame + 1))
        assert cell.center().x() == pytest.approx(x)
    assert layer._frame_edge_to_x(2, rect) == canvas._edge_x(2)
    assert layer._frame_edge_to_x(5, rect) == rect.right()


def test_clip_hit_uses_source_time_before_hit_padding(qtbot):
    source = SimpleNamespace(get_timeline_media_clips=lambda: [
        dict(clip_id="slow", start_frame=0, end_frame=1),
        dict(clip_id="fast", start_frame=2, end_frame=4),
    ])
    layer = TimelineTrackLayer()
    qtbot.addWidget(layer)
    layer.set_visible_range(0, 4)
    layer.set_time_map(_mixed_time_map())
    layer.set_track_slices([MediaClipTrack(source).build_slice(TimelineTrackContext(5, 0, 1, 0, 0, 4, 1))])
    _, _, lane = layer._media_clip_layout()
    # The first two frames occupy half of the source time, not two fifths.
    for offset, anchor in [(-1, 0), (0, 2), (1, 2)]:
        hit = layer._hit_test_item(lane.center() + QPointF(offset, 0))
        assert hit.item.anchor_frame == anchor


def test_inverse_returns_nearest_visible_source_pts_with_bounded_queries():
    calls = []
    def timing(frame):
        calls.append(frame)
        return SimpleNamespace(timeline_timestamp_ns=frame * frame, duration_ns=2 * frame + 1)
    time_map = SimpleNamespace(frame_count=1_000_000, frame_timing=timing)
    ratio = frame_ratio_for_time_map(time_map, 100, 999_999, 123_456)
    calls.clear()
    assert frame_for_time_ratio(time_map, 100, 999_999, ratio) == 123_456
    assert len(calls) <= 26
    assert frame_for_time_ratio(time_map, 100, 999_999, 0) == 100
    assert frame_for_time_ratio(time_map, 100, 999_999, 1) == 999_999


def test_unknown_clock_falls_back_to_frame_projection_and_never_fabricates_hover_time(qtbot):
    unknown = SimpleNamespace(frame_count=5, frame_timing=lambda frame: SimpleNamespace(
        timeline_timestamp_ns=None, duration_ns=None, timestamp_quality="unknown"))
    assert frame_ratio_for_time_map(unknown, 1, 3, 2) == .5
    assert frame_ratio_for_time_map(unknown, 1, 3, 2, edge=True) == pytest.approx(1 / 3)
    assert frame_ratio_for_time_map(unknown, 1, 3, 4, edge=True) == 1
    assert frame_for_time_ratio(unknown, 1, 3, .5) == 2
    assert [frame_for_time_ratio(unknown, 1, 3, ratio) for ratio in (0, .32, .34, .99, 1)] == [1, 1, 2, 3, 3]
    assert [boundary_for_time_ratio(unknown, 1, 3, ratio) for ratio in (0, .2, .6, 1)] == [0, 1, 2, 3]
    canvas = TimelineNavigationStrip()
    qtbot.addWidget(canvas)
    canvas.set_frame_count(5)
    canvas.set_frame_rate(30)
    canvas.set_time_map(unknown)
    timestamps = []
    canvas.hovered_timestamp_changed.connect(timestamps.append)
    canvas._emit_hover(2)
    assert timestamps == []
    assert canvas._format_ruler_label(2) == "3 · —"


def test_final_unknown_duration_preserves_known_pts_projection():
    time_map = SimpleNamespace(frame_count=3, frame_timing=lambda frame: SimpleNamespace(
        timeline_timestamp_ns=(0, 100, 1000)[frame], duration_ns=None))
    assert frame_ratio_for_time_map(time_map, 0, 2, 1, edge=True) == .1
    assert frame_ratio_for_time_map(time_map, 0, 2, 1) == .55
    assert frame_for_time_ratio(time_map, 0, 2, .1) == 1
