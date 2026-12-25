from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.capture.domain.media_timing import MediaTimeMap, TimelineTimeMap
from screen_selector.cv.timeline.bridges.capture_bridge import CaptureBridge
from screen_selector.cv.timeline.bridges.playback_bridge import PlaybackBridge
from screen_selector.cv.timeline.bridges.source_timing import source_timestamp_ms
from screen_selector.cv.timeline.frame_badge import FrameBadge
from screen_selector.cv.timeline.state import TimelineBackendSnapshot, TimelineRuntimeState, merge_runtime_state


def _map():
    first = MediaSourceSpec(kind="video_file", path="first.mkv", frame_count=2, fps=10,
        frame_timing=MediaTimeMap((1_000_000_000, 1_100_000_000), (100_000_000, 200_000_000)))
    second = MediaSourceSpec(kind="video_file", path="second.mkv", frame_count=2, fps=25,
        frame_timing=MediaTimeMap((4_000_000_000, 4_060_000_000), (60_000_000, 40_000_000)))
    clips = [dict(clip_id=spec.clip_id, asset_id=spec.asset_id, asset_revision_id=spec.asset_revision_id,
                  start_frame=start, end_frame=start + 1) for spec, start in ((first, 0), (second, 2))]
    return TimelineTimeMap(clips, [first, second]), (first, second)


class _Source(QObject):
    frame_changed = Signal(int)
    current_frame_changed = Signal(int)
    frame_count_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.timing, self.specs = _map()
        self.capture_settings = SimpleNamespace(fps=4)
        self.frame_manager = SimpleNamespace(get_timeline_time_map=lambda: self.timing,
            get_timeline_media_source_specs=lambda: self.specs, has_external_source=lambda: bool(self.specs))

    def get_frame_count(self):
        return 4

    def get_current_frame_number(self):
        return 3

    def get_frame_info(self):
        return dict(current_frame=3, total_frames=4, frame_rate=4)


@pytest.mark.parametrize("bridge_class", [CaptureBridge, PlaybackBridge])
def test_bridges_deliver_exact_mixed_time_and_clear_it_for_live_source(qapp, bridge_class):
    source = _Source()
    bridge = bridge_class(source)
    state = TimelineRuntimeState()
    def receive(snapshot):
        nonlocal state
        state = merge_runtime_state(state, snapshot)
    bridge.snapshot_ready.connect(receive)
    bridge.bind()
    try:
        assert state.frame_rate == 0
        assert state.current_timestamp_ms == 360
        assert state.total_duration_ms == 400
        assert state.source_timestamp_ns == 4_060_000_000
        assert state.timestamp_quality == "exact_pts"
        source.frame_changed.emit(2)
        source.current_frame_changed.emit(2)
        assert state.current_timestamp_ms == 300
        assert source_timestamp_ms(SimpleNamespace(model=source), 2) == 300
        source.timing, source.specs = None, ()
        bridge.sync_now()
        assert state.time_map is None
        assert state.current_timestamp_ms == 750
        assert state.timestamp_quality == "derived_cfr"
    finally:
        bridge.unbind()


def test_badge_shows_mixed_source_time_and_explicit_estimate(qtbot):
    badge = FrameBadge()
    qtbot.addWidget(badge)
    badge.set_frame_count(4)
    badge.set_frame_rate(0)
    badge.set_current_timestamp(360)
    badge.set_time_context(True, "exact_pts", 4_060_000_000)
    assert badge.timestamp_label.text() == "00:00:00.360"
    assert "4060000000" in badge.timestamp_label.toolTip()
    badge.set_time_context(True, "derived_cfr", 4_060_000_000)
    assert badge.timestamp_label.text() == "≈ 00:00:00.360"
    assert "номинальной" in badge.timestamp_label.toolTip()
    badge.retranslate_ui()
    assert "4060000000" in badge.timestamp_label.accessibleDescription()
    badge.set_time_context(False, "unknown", 4_060_000_000)
    assert badge.timestamp_label.text() == "—"
    assert "4060000000" in badge.timestamp_label.toolTip()


def test_cursor_only_keeps_map_but_count_before_replacement_discards_it():
    timing, _ = _map()
    state = merge_runtime_state(TimelineRuntimeState(), TimelineBackendSnapshot(
        frame_count=4, frame_rate=0, time_map=timing, time_map_updated=True, current_frame=3))
    state = merge_runtime_state(state, TimelineBackendSnapshot(current_frame=2))
    assert state.current_timestamp_ms == 300
    state = merge_runtime_state(state, TimelineBackendSnapshot(frame_count=2))
    assert state.current_frame == 1
    assert state.time_map is None
    assert not state.time_known
    assert state.current_timestamp_ms == 0
    assert state.total_duration_ms == 0


def _replacement_map(count):
    spec = MediaSourceSpec(kind="video_file", path="replacement.mkv", frame_count=count, fps=25,
        frame_timing=MediaTimeMap(tuple(2_000_000_000 + index * 80_000_000 for index in range(count)),
                                 (80_000_000,) * count))
    clip = dict(clip_id=spec.clip_id, asset_id=spec.asset_id, asset_revision_id=spec.asset_revision_id,
                start_frame=0, end_frame=count - 1)
    return TimelineTimeMap([clip], [spec])


@pytest.mark.parametrize("count", [2, 6])
def test_transit_count_invalidates_map_and_old_rate_until_matching_projection(count):
    previous, _ = _map()
    state = merge_runtime_state(TimelineRuntimeState(), TimelineBackendSnapshot(
        frame_count=4, frame_rate=25, time_map=previous, time_map_updated=True, current_frame=3))
    transit = merge_runtime_state(state, TimelineBackendSnapshot(frame_count=count))
    assert transit.time_map is None
    assert transit.frame_rate == 0
    assert transit.timestamp_quality == "unknown"
    assert not transit.time_known
    assert transit.source_timestamp_ns is None
    assert transit.frame_duration_ns is None
    assert transit.current_timestamp_ms == transit.total_duration_ms == 0
    assert state.time_map is previous  # The old immutable runtime snapshot stays intact.
    replacement = _replacement_map(count)
    complete = merge_runtime_state(transit, TimelineBackendSnapshot(
        time_map=replacement, time_map_updated=True, current_frame=count - 1))
    assert complete.time_map is replacement
    assert complete.timestamp_quality == "exact_pts"
    assert complete.current_timestamp_ms == (count - 1) * 80
    assert complete.total_duration_ms == count * 80


def test_matching_count_and_map_replacement_is_applied_atomically():
    previous, _ = _map()
    state = merge_runtime_state(TimelineRuntimeState(), TimelineBackendSnapshot(
        frame_count=4, time_map=previous, time_map_updated=True, current_frame=3))
    replacement = _replacement_map(6)
    complete = merge_runtime_state(state, TimelineBackendSnapshot(
        frame_count=6, time_map=replacement, time_map_updated=True, current_frame=5))
    assert complete.time_map is replacement
    assert complete.current_timestamp_ms == 400
    assert complete.timestamp_quality == "exact_pts"


def test_explicit_stale_map_with_new_count_is_discarded():
    previous, _ = _map()
    state = merge_runtime_state(TimelineRuntimeState(), TimelineBackendSnapshot(
        frame_count=6, time_map=previous, time_map_updated=True, current_frame=5))
    assert state.time_map is None
    assert not state.time_known
    assert state.timestamp_quality == "unknown"
    assert state.current_timestamp_ms == state.total_duration_ms == 0
