from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from screen_selector.capture.application.playback_controller import PlaybackController


class _Frames(QObject):
    frames_cleared = Signal()
    frame_count_changed = Signal(int)
    current_frame_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.count = 20

    def get_frame_count(self):
        return self.count

    def get_timeline_media_clips(self):
        return ()


class _Settings(QObject):
    fps_changed = Signal(int)
    fps = 10


@pytest.fixture
def playback(qapp):
    frames = _Frames()
    settings = _Settings()
    controller = PlaybackController(frames, settings)
    yield SimpleNamespace(controller=controller, frames=frames)
    controller.cleanup()


def test_selected_ranges_merge_clip_and_skip_gaps(playback):
    controller = playback.controller
    controller.set_playback_ranges([(9, 7), (2, 3), (3, 4), (-5, -2), (30, 40)], "selected")
    assert controller.playback_ranges == ((2, 4), (7, 9))
    seen = []
    controller.frame_changed.connect(seen.append)
    controller.start_playback()
    for _ in range(6):
        controller._next_playback_frame()
    assert seen == [2, 3, 4, 7, 8, 9]
    assert not controller.is_playing
    assert controller.current_frame_index == 9
    controller.start_playback()
    assert controller.current_frame_index == 2


def test_loop_restarts_first_selected_range(playback):
    controller = playback.controller
    controller.set_playback_ranges([(2, 2), (7, 7)], "selected")
    controller.set_loop_playback(True)
    controller.start_playback()
    controller._next_playback_frame()
    controller._next_playback_frame()
    assert controller.current_frame_index == 2
    assert controller.is_playing


@pytest.mark.parametrize("mode", ["active", "selected"])
def test_empty_selection_never_falls_back_to_whole(playback, mode):
    controller = playback.controller
    errors = []
    controller.error_occurred.connect(errors.append)
    controller.set_playback_ranges([], mode)
    controller.start_playback()
    assert errors
    assert not controller.is_playing
    assert controller.current_frame_index == 0


def test_pause_resume_and_manual_seek_scope_boundary(playback):
    controller = playback.controller
    controller.set_playback_ranges([(2, 4), (7, 9)], "selected")
    controller.go_to_frame(3)
    controller.start_playback()
    controller.stop_playback()
    controller.start_playback()
    assert controller.current_frame_index == 3
    controller.go_to_frame(8)
    assert controller.is_playing
    controller.go_to_frame(5)
    assert not controller.is_playing
    assert controller.current_frame_index == 5
    controller.start_playback()
    assert controller.current_frame_index == 2


def test_scope_change_pauses_and_retains_playhead(playback):
    controller = playback.controller
    controller.go_to_frame(5)
    controller.start_playback()
    controller.set_playback_ranges([(2, 3)], "active")
    assert not controller.is_playing
    assert controller.current_frame_index == 5
    controller.start_playback()
    controller.set_playback_ranges([(2, 3)], "active")
    assert controller.is_playing


def test_source_count_change_clamps_and_pauses_and_clear_keeps_empty_scope(playback):
    controller = playback.controller
    controller.set_playback_ranges([(2, 4), (7, 9)], "selected")
    controller.start_playback()
    playback.frames.count = 4
    playback.frames.frame_count_changed.emit(4)
    assert controller.playback_ranges == ((2, 3),)
    assert not controller.is_playing
    playback.frames.count = 0
    playback.frames.frames_cleared.emit()
    assert controller.playback_scope == "selected"
    assert controller.playback_ranges == ()
    playback.frames.count = 20
    controller.start_playback()
    assert not controller.is_playing


def test_direct_frame_manager_seek_outside_scope_pauses(playback):
    controller = playback.controller
    controller.set_playback_ranges([(2, 4)], "active")
    controller.start_playback()
    playback.frames.current_frame_changed.emit(8)
    assert not controller.is_playing
    assert controller.current_frame_index == 8


@pytest.mark.parametrize("ranges", [[(1.5, 2)], [(True, 2)], [(float("nan"), 2)], [(1, 2, 3)]])
def test_invalid_ranges_do_not_change_scope(playback, ranges):
    controller = playback.controller
    with pytest.raises(ValueError):
        controller.set_playback_ranges(ranges, "selected")
    assert controller.playback_scope == "whole"


def test_scope_input_is_bounded(playback):
    with pytest.raises(ValueError, match="Too many"):
        playback.controller.set_playback_ranges(((0, 0) for _ in range(4097)), "selected")


def test_selected_playback_uses_current_frame_duration(playback):
    playback.frames.get_frame_duration_ns = lambda frame: {2: 40_000_000, 7: 80_000_000}.get(frame)
    controller = playback.controller
    controller.set_playback_ranges([(2, 2), (7, 7)], "selected")
    controller.start_playback()
    assert controller._playback_timer.interval() == 40
    controller._next_playback_frame()
    assert controller._playback_timer.interval() == 80
    controller.set_playback_speed(2)
    assert controller._playback_timer.interval() == 40


def test_view_filter_intersects_selected_scope_without_rewriting_it(playback):
    controller = playback.controller
    controller.set_playback_ranges(((2, 6), (9, 12)), "selected")
    controller.set_playback_frame_filter(((1, 3), (5, 5), (10, 14)))
    assert controller.playback_scope == "selected"
    assert controller.playback_ranges == ((2, 6), (9, 12))
    assert controller._effective_playback_ranges() == ((2, 3), (5, 5), (10, 12))
    seen = []
    controller.frame_changed.connect(seen.append)
    controller.start_playback()
    for _ in range(6):
        controller._next_playback_frame()
    assert seen == [2, 3, 5, 10, 11, 12]
    assert not controller.is_playing
    controller.set_playback_frame_filter(None)
    assert controller._effective_playback_ranges() == ((2, 6), (9, 12))


def test_view_filter_change_pauses_and_empty_is_not_whole(playback):
    controller = playback.controller
    controller.start_playback()
    controller.set_playback_frame_filter(((2, 2), (5, 5)))
    assert not controller.is_playing
    controller.start_playback()
    assert controller.current_frame_index == 2
    controller.set_playback_frame_filter(((2, 2), (5, 5)))
    assert controller.is_playing
    controller.set_playback_frame_filter(())
    assert not controller.is_playing
    controller.start_playback()
    assert not controller.is_playing
    controller.set_playback_frame_filter(None)
    controller.start_playback()
    assert controller.is_playing


def test_view_filter_has_no_4096_run_limit_and_loops_exact_scope(playback):
    controller = playback.controller
    playback.frames.count = 10000
    ranges = tuple((frame, frame) for frame in range(0, 10000, 2))
    controller.set_playback_frame_filter(ranges)
    assert len(controller.playback_frame_filter) == 5000
    controller.set_loop_playback(True)
    controller.go_to_frame(9998)
    controller.start_playback()
    controller._next_playback_frame()
    assert controller.current_frame_index == 0
    assert controller.is_playing


def test_view_filter_clamps_on_count_change_and_clear_stays_empty_until_reprojection(playback):
    controller = playback.controller
    controller.set_playback_frame_filter(((2, 5), (8, 9)))
    controller.start_playback()
    playback.frames.count = 4
    playback.frames.frame_count_changed.emit(4)
    assert controller.playback_frame_filter == ((2, 3),)
    assert not controller.is_playing
    playback.frames.frames_cleared.emit()
    assert controller.playback_frame_filter == ()
    controller.start_playback()
    assert not controller.is_playing
    controller.set_playback_frame_filter(None)
    playback.frames.frames_cleared.emit()
    assert controller.playback_frame_filter is None


@pytest.mark.parametrize("value", [((frame, frame) for frame in range(2)), "all", ((True, 2),), ((1.5, 2),)])
def test_invalid_view_filter_preserves_previous_scope(playback, value):
    controller = playback.controller
    controller.set_playback_frame_filter(((2, 3),))
    with pytest.raises(ValueError):
        controller.set_playback_frame_filter(value)
    assert controller.playback_frame_filter == ((2, 3),)
