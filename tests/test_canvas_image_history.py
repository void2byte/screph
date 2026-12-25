"""History of the images one Canvas pane has shown (pure model)."""

import pytest

from screen_selector.selector.domain.canvas_image_history import (
    CanvasImageHistory,
    ImageDisplay,
)


def _frame(key, presentation="source"):
    return ImageDisplay(image_key=key, presentation_id=presentation, frame_ref=key)


def _history(*keys, dwell=0.0, start=0.0, gap=10.0, limit=200):
    history = CanvasImageHistory(dwell_seconds=dwell, limit=limit)
    for index, key in enumerate(keys):
        history.observe(_frame(key), now=start + index * gap, wall_time=1000.0 + index)
    return history


def _keys(history):
    return [entry.display.image_key for entry in history.entries]


def test_images_are_recorded_in_order_and_a_republished_image_is_not_repeated():
    history = _history("a:0", "a:1")
    assert not history.observe(_frame("a:1"), now=100, wall_time=0)
    assert _keys(history) == ["a:0", "a:1"]
    assert history.cursor == 1


def test_a_new_presentation_of_the_same_image_is_a_new_entry():
    history = _history("a:0")
    history.observe(_frame("a:0", "processed"), now=20, wall_time=0)
    assert [entry.display.identity for entry in history.entries] == [
        ("a:0", "source"), ("a:0", "processed")]


def test_stepping_back_keeps_the_later_images_and_a_new_image_is_appended():
    history = _history("a:0", "a:1", "a:2")
    entry = history.request(history.step_target(-1))
    assert entry.display.image_key == "a:1"
    # The owner shows the frame; the pane reports it.
    history.observe(_frame("a:1"), now=100, wall_time=0)
    assert history.cursor == 1
    assert _keys(history) == ["a:0", "a:1", "a:2"]
    assert history.step_target(1) == 2
    # The agent shows another frame meanwhile: it goes to the end.
    history.observe(_frame("a:7"), now=200, wall_time=0)
    assert _keys(history) == ["a:0", "a:1", "a:2", "a:7"]
    assert history.cursor == 3


def test_an_image_shown_while_a_request_is_pending_is_recorded_as_usual():
    history = _history("a:0", "a:1")
    history.request(0)
    history.observe(_frame("a:5"), now=100, wall_time=0)
    assert _keys(history) == ["a:0", "a:1", "a:5"]
    assert history.pending_entry_id is None
    # The late arrival of the requested frame is a new display, not a jump back.
    history.observe(_frame("a:0"), now=200, wall_time=0)
    assert _keys(history) == ["a:0", "a:1", "a:5", "a:0"]


def test_requesting_the_image_already_shown_moves_the_cursor_at_once():
    history = _history("a:0", "a:1", "a:0")
    entry = history.request(0)
    assert history.cursor == 0 and history.pending_entry_id is None
    assert entry.visited


def test_passing_images_are_replaced_instead_of_piling_up():
    history = CanvasImageHistory(dwell_seconds=0.6)
    history.observe(_frame("a:0"), now=0.0, wall_time=0)
    # Playback: frames follow each other faster than the dwell time.
    for index, now in enumerate((5.0, 5.1, 5.2, 5.3), start=1):
        history.observe(_frame(f"a:{index}"), now=now, wall_time=0)
    assert _keys(history) == ["a:0", "a:4"]
    # A frame that stayed on screen is kept.
    history.observe(_frame("a:9"), now=9.0, wall_time=0)
    assert _keys(history) == ["a:0", "a:4", "a:9"]


def test_a_passing_image_with_actions_or_reached_by_navigation_is_kept():
    history = CanvasImageHistory(dwell_seconds=0.6)
    history.observe(_frame("a:0"), now=0.0, wall_time=0)
    history.observe(_frame("a:1"), now=5.0, wall_time=0)
    history.mark_acted()
    history.observe(_frame("a:2"), now=5.1, wall_time=0)
    assert _keys(history) == ["a:0", "a:1", "a:2"]
    history.request(0)
    history.observe(_frame("a:0"), now=5.2, wall_time=0)
    history.observe(_frame("a:3"), now=5.3, wall_time=0)
    assert _keys(history) == ["a:0", "a:1", "a:2", "a:3"]


def test_jumps_go_to_the_nearest_image_with_actions():
    history = _history("a:0", "a:1", "a:2", "a:3", "a:4")
    for index in (1, 3):
        history.request(index)
        history.observe(_frame(f"a:{index}"), now=100 + index, wall_time=0)
        history.mark_acted()
    history.request(4)
    history.observe(_frame("a:4"), now=200, wall_time=0)
    assert history.jump_target(-1) == 3
    history.request(3)
    history.observe(_frame("a:3"), now=300, wall_time=0)
    assert history.jump_target(-1) == 1
    assert history.jump_target(1) is None
    assert history.step_target(1) == 4


def test_unreachable_entries_are_skipped_by_steps_and_jumps():
    history = _history("a:0", "gone", "a:2")
    reachable = lambda entry: entry.display.image_key != "gone"
    assert history.step_target(-1, reachable=reachable) == 0
    assert history.step_target(-1) == 1


def test_the_oldest_entries_are_dropped_beyond_the_limit():
    history = _history(*(f"a:{index}" for index in range(5)), limit=3)
    assert _keys(history) == ["a:2", "a:3", "a:4"]
    assert history.cursor == 2


def test_mark_acted_marks_only_the_current_entry_once():
    history = _history("a:0", "a:1")
    assert history.mark_acted()
    assert not history.mark_acted()
    assert [entry.acted for entry in history.entries] == [False, True]


def test_clear_and_invalid_requests():
    history = _history("a:0")
    with pytest.raises(IndexError):
        history.request(3)
    history.clear()
    assert history.entries == () and history.cursor == -1 and history.current is None
    assert history.step_target(-1) is None and history.jump_target(1) is None
