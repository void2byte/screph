"""Delayed polling advances the animation timeline without accumulating holds."""
from types import SimpleNamespace

import pytest

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.panel_focus import CapturePanelFocus
from application_test_lab.guided_tour.visibility import animate_presentation
from application_test_lab.journeys.base import AwaitCondition


@pytest.mark.parametrize("condition_kind", ["tuple", "journey"])
def test_delayed_polls_keep_one_total_hold_and_skip_expired_frames(condition_kind):
    class Owner:
        def __init__(self):
            self.now = 0.
            self.clock = ActiveClock(lambda: self.now)
            self.holds = []

        def settle(self, seconds):
            self.holds.append(seconds)
            deadline = self.clock.elapsed() + seconds
            predicate = lambda: self.clock.elapsed() >= deadline
            if condition_kind == "journey":
                return AwaitCondition(predicate, "hold", deadline + 5, self.now)
            return predicate, "hold", deadline + 5

    owner = Owner()
    positions = []
    request = animate_presentation(owner.settle, .6, positions.append)
    predicate = request.predicate if condition_kind == "journey" else request[0]
    assert not predicate()
    owner.now = .2
    assert not predicate()
    owner.now = .5
    assert not predicate()
    owner.clock.pause()
    owner.now = .9
    assert not predicate()
    assert positions[-1] == positions[-2]
    owner.clock.resume()
    owner.now = 1.02
    assert predicate()
    assert owner.holds == [.6]
    assert positions[0] == 0.
    assert 0 < positions[1] < positions[2] < 1
    assert positions[-1] == 1.


def test_dock_resize_keeps_exact_destination_and_close_restoration(monkeypatch):
    from application_test_lab.guided_tour import panel_focus
    monkeypatch.setattr(panel_focus, "isValid", lambda _: True)

    class Owner:
        now = 0.
        clock = SimpleNamespace(elapsed=lambda: owner.now)
        def settle(self, seconds):
            assert seconds == .6
            return lambda: self.now >= .6, "hold", 5.6

    owner = Owner()
    dock = SimpleNamespace(height=lambda: 200)
    sizes = []
    selector = SimpleNamespace(capture_dock=dock,
        resizeDocks=lambda _docks, heights, _orientation: sizes.append(heights[0]))
    focus = CapturePanelFocus(selector, owner.settle)
    focus.original_height = 200
    flow = focus._resize(500)
    request = next(flow)
    assert not request[0]()
    owner.now = .3
    assert not request[0]()
    assert sizes[-1] == 350
    owner.now = .65
    assert request[0]()
    with pytest.raises(StopIteration):
        next(flow)
    assert sizes[-1] == 500
    focus.close()
    assert sizes[-1] == 200
