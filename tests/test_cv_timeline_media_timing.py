from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from screen_selector.capture.domain.external_sources import MediaSourceSpec
from screen_selector.cv.timeline.bridges.capture_bridge import CaptureBridge
from screen_selector.cv.timeline.bridges.playback_bridge import PlaybackBridge
from screen_selector.cv.timeline.frame_badge import FrameBadge


class Source(QObject):
    current_frame_changed = Signal(int)
    frame_changed = Signal(int)

    def __init__(self, specs):
        super().__init__()
        self.specs = specs
        self.capture_settings = SimpleNamespace(fps=4)
        self.frame_manager = SimpleNamespace(
            get_timeline_media_source_specs=lambda: self.specs,
        )

    def get_fps(self):
        return self.capture_settings.fps

    def get_frame_count(self):
        return 40

    def get_current_frame_number(self):
        return 20

    def get_frame_info(self):
        return dict(current_frame=20, total_frames=40, frame_rate=4)


@pytest.mark.parametrize('bridge_class', [CaptureBridge, PlaybackBridge])
@pytest.mark.parametrize('rates, expected', [
    ([10], '00:00:02.000'),
    ([10, 10], '00:00:02.000'),
    ([10, 25], '—'),
    ([0], '—'),
    ([], '00:00:05.000'),
])
def test_both_bridges_project_media_time_and_restore_capture_time(qtbot, bridge_class, rates, expected):
    source = Source(tuple(MediaSourceSpec(kind='video_file', path='fixture.avi', fps=fps) for fps in rates))
    bridge = bridge_class(source)
    badge = FrameBadge()
    qtbot.addWidget(badge)

    def apply(snapshot):
        if snapshot.frame_count is not None:
            badge.set_frame_count(snapshot.frame_count)
        badge.set_frame_rate(snapshot.frame_rate)
        badge.set_current_frame(snapshot.current_frame)
        badge.set_current_timestamp(snapshot.current_timestamp_ms)

    bridge.snapshot_ready.connect(apply)
    bridge.bind()
    try:
        assert badge.timestamp_label.text() == expected
        source.current_frame_changed.emit(20)
        source.frame_changed.emit(20)
        assert badge.timestamp_label.text() == expected
        assert source.capture_settings.fps == 4
        source.specs = ()
        bridge.sync_now()
        assert badge.timestamp_label.text() == '00:00:05.000'
    finally:
        bridge.unbind()


@pytest.mark.parametrize('bridge_class', [CaptureBridge, PlaybackBridge])
def test_image_collection_does_not_acquire_capture_timing(qapp, bridge_class):
    source = Source((MediaSourceSpec(kind='image_folder', path='frames'),))
    snapshots = []
    bridge = bridge_class(source)
    bridge.snapshot_ready.connect(snapshots.append)
    bridge.sync_now()
    assert snapshots[-1].frame_rate == 0
