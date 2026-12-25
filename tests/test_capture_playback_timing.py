"""Playback cadence follows the current video without inventing timeline time."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from screen_selector.capture.application.playback_controller import PlaybackController


class _Frames(QObject):
    frames_cleared = Signal()
    frame_count_changed = Signal(int)
    current_frame_changed = Signal(int)

    def __init__(self, clips, count):
        super().__init__()
        self.clips = clips
        self.count = count

    def get_frame_count(self):
        return self.count

    def get_timeline_media_clips(self):
        return self.clips


class _Settings(QObject):
    fps_changed = Signal(int)
    fps = 4


def _clip(start, end, fps, kind="video_file"):
    return dict(start_frame=start, end_frame=end, fps=fps, source_kind=kind)


@pytest.fixture
def playback(qapp):
    frames = _Frames([_clip(0, 2, 10), _clip(3, 5, 25)], 6)
    settings = _Settings()
    controller = PlaybackController(frames, settings)
    yield SimpleNamespace(controller=controller, frames=frames, settings=settings)
    controller.cleanup()


def test_current_clip_rate_updates_on_seek_speed_and_capture_setting(playback):
    controller = playback.controller
    assert controller._playback_timer.interval() == 100
    controller.go_to_frame(3)
    assert controller._playback_timer.interval() == 40
    controller.set_playback_speed(2)
    assert controller._playback_timer.interval() == 20
    playback.settings.fps = 10
    playback.settings.fps_changed.emit(10)
    assert controller._playback_timer.interval() == 20
    playback.frames.current_frame_changed.emit(1)
    assert controller._playback_timer.interval() == 50


def test_playback_crosses_clip_boundary_and_loop_with_each_clip_rate(playback):
    controller = playback.controller
    controller.go_to_frame(2)
    controller.start_playback()
    controller._next_playback_frame()
    assert controller.current_frame_index == 3
    assert controller._playback_timer.interval() == 40
    controller.go_to_frame(5)
    controller.set_loop_playback(True)
    controller._next_playback_frame()
    assert controller.current_frame_index == 0
    assert controller._playback_timer.interval() == 100
    assert controller._playback_completed is False


def test_same_rate_frame_feedback_does_not_restart_running_timer(playback):
    controller = playback.controller
    controller.start_playback()
    timer_id = controller._playback_timer.timerId()
    assert timer_id != -1
    playback.frames.current_frame_changed.emit(1)
    playback.settings.fps_changed.emit(4)
    assert controller._playback_timer.timerId() == timer_id


@pytest.mark.parametrize("clips", [
    [],
    [_clip(0, 5, 0)],
    [_clip(0, 5, float("nan"))],
    [_clip(0, 5, 0, kind="image_folder")],
])
def test_untimed_sources_keep_configured_viewing_cadence(playback, clips):
    playback.frames.clips = clips
    playback.frames.frame_count_changed.emit(6)
    assert playback.controller._playback_timer.interval() == 250


def test_video_interval_rounds_once_after_applying_speed(playback):
    playback.frames.clips = [_clip(0, 5, 30)]
    playback.controller.set_playback_speed(0.25)
    assert playback.controller._playback_timer.interval() == 133


def test_finishing_playback_keeps_last_valid_frame_and_previous_navigation(playback, qtbot):
    controller = playback.controller
    controller.go_to_frame(5)
    controller.start_playback()
    with qtbot.waitSignal(controller.playback_finished, timeout=1000):
        controller._next_playback_frame()
    assert controller.playback_state == "stopped"
    assert controller.current_frame_index == 5
    controller.prev_frame()
    assert controller.current_frame_index == 4


def test_repeat_play_after_natural_completion_publishes_first_frame(playback, qtbot):
    controller = playback.controller
    controller.go_to_frame(5)
    controller.start_playback()
    controller._next_playback_frame()
    assert controller.current_frame_index == 5
    assert controller._playback_completed is True
    with qtbot.waitSignal(controller.frame_changed, timeout=1000) as restarted:
        controller.start_playback()
    assert restarted.args == [0]
    assert controller.current_frame_index == 0
    assert controller.playback_state == "playing"
    assert controller._playback_completed is False
    assert controller._playback_timer.interval() == 100


def test_manual_same_frame_seek_after_completion_keeps_requested_last_frame(playback):
    controller = playback.controller
    controller.go_to_frame(5)
    controller.start_playback()
    controller._next_playback_frame()
    controller.go_to_frame(5)
    controller.start_playback()
    assert controller.current_frame_index == 5
    assert controller._playback_completed is False
