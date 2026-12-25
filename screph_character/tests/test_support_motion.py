"""Temporal support behavior without a GUI, geometry owner or second motion engine."""
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from screph_character.robot_interactions.engine import MotionFrame
from screph_character.robot_interactions.geometry import Point
from screph_character.support_motion import SupportController


@dataclass(frozen=True)
class Landing:
    feet: Point


def controller():
    state = SimpleNamespace(landing=Landing(Point(100, 200)), calls=0)
    motion = SimpleNamespace(position=Point(100, 200), busy=False,
                             frame=MotionFrame(Point(100, 200)))
    actor = SimpleNamespace(motion=motion)
    def resolve(actor, previous):
        state.calls += 1
        return state.landing
    def under_feet(actor, feet, **kwargs):
        state.calls += 1
        return state.landing
    return SupportController(actor, resolver=resolve, under_feet=under_feet), state


def test_auto_attachment_and_horizontal_platform_follow():
    support, state = controller()
    assert support.update(.01).desired_feet == Point(100, 200)
    state.landing = Landing(Point(130, 200))
    frame = support.update(.02)
    assert frame.desired_feet == Point(130, 200)
    assert frame.owns_position and frame.phase == "standing"
    assert support.actor.motion.position == Point(100, 200)  # root owns placement


def test_authored_hover_does_not_attach_to_a_nearby_platform_until_released():
    support, state = controller()
    support.force_hover()
    for _ in range(12):
        frame = support.update(.1)
        assert frame.phase == "hover" and frame.airborne and frame.thrust > 0
    assert state.calls == 0 and support.landing is None
    support.detach()
    assert support.update(.1).phase == "standing"


def test_temporary_gesture_owner_returns_to_the_same_authored_hover_choice():
    support, state = controller()
    support.force_hover()
    frame = support.update(.1, enabled=False)
    assert frame.thrust == 0 and not frame.owns_position
    assert support.update(.1).phase == "hover" and state.calls == 0


def test_upward_start_compresses_once_during_continuous_motion():
    support, state = controller()
    support.update(.01)
    state.landing = Landing(Point(100, 199))
    frame = support.update(.04)
    assert frame.phase == "compress" and frame.squash < 1 and frame.knee > 0
    assert frame.desired_feet == state.landing.feet and not frame.airborne
    for step in range(12):
        state.landing = Landing(Point(100, 198-step))
        frame = support.update(.04)
    assert frame.phase == "standing" and frame.squash == 1 and frame.knee == 0


def test_downward_start_lifts_then_returns_to_moving_platform():
    support, state = controller()
    support.update(.01)
    state.landing = Landing(Point(100, 201))
    frame = support.update(.09)
    assert frame.phase == "bounce" and frame.airborne
    assert frame.desired_feet.y < state.landing.feet.y and frame.thrust > 0
    for step in range(6):
        state.landing = Landing(Point(100, 202+step))
        frame = support.update(.09)
    assert frame.phase == "standing" and not frame.airborne
    assert frame.desired_feet == state.landing.feet


def test_pause_freezes_geometry_and_response():
    support, state = controller()
    support.update(.01)
    state.landing = Landing(Point(100, 201))
    frame = support.update(.09)
    calls = state.calls
    state.landing = Landing(Point(100, 500))
    for _ in range(10):
        assert support.update(0) == frame
    assert state.calls == calls


def test_lost_support_enters_hover_without_engine_commands():
    support, state = controller()
    support.update(.01)
    state.landing = None
    frame = support.update(.05)
    assert support.landing is None
    assert frame.phase == "hover" and frame.airborne and frame.thrust > 0
    assert not frame.owns_position and frame.desired_feet is None


@pytest.mark.parametrize("owner", ["disabled", "travel"])
def test_priority_owner_releases_attachment_and_hover(owner):
    support, state = controller()
    support.update(.01)
    support.actor.motion.busy = owner == "travel"
    calls = state.calls
    frame = support.update(.02, enabled=owner != "disabled")
    assert support.landing is None and not frame.owns_position
    assert frame.thrust == 0 and not frame.airborne and state.calls == calls


def test_reversal_or_new_start_rearms_short_response():
    support, state = controller()
    support.update(.01)
    state.landing = Landing(Point(100, 199))
    assert support.update(.1).phase == "compress"
    state.landing = Landing(Point(100, 201))
    assert support.update(.1).phase == "bounce"
    support.update(.4)
    state.landing = Landing(Point(100, 202))
    assert support.update(.1).phase == "bounce"


@pytest.mark.parametrize("seconds", [-1, float("nan"), float("inf")])
def test_invalid_timestep_rejected(seconds):
    support, _ = controller()
    with pytest.raises(ValueError, match="timestep"):
        support.update(seconds)
