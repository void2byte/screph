"""Small-scale interaction and movement use the same poses in playback and on screen."""

import math

import pytest
from PySide6.QtCore import QPointF

from screph_character import ContactGestures, RobotActor
from screph_character.robot_flight import glide_anchor


@pytest.fixture
def figure(qtbot):
    actor = RobotActor(overlay=False, base_scale=.36, widget_surfaces=False)
    qtbot.addWidget(actor)
    actor.timer.stop()
    actor.resize(700, 500)
    actor.show()  # A visible viewport owns the world's bounds, not the item's initial scene rect.
    actor.place(QPointF(500., 15.))
    yield actor
    actor.stop()


def test_glide_eases_in_an_arch_and_the_jet_tracks_the_trajectory():
    a, b = QPointF(615., 11.), QPointF(210., 430.)
    seconds = 3.8

    def sample(t):
        progress = .5 - .5 * math.cos(math.pi * t / seconds)
        return glide_anchor(a, b, progress, seconds)

    assert sample(0.) == (a, None) and sample(seconds) == (b, None)
    middle, (velocity, _) = sample(seconds / 2)
    assert middle.x() == pytest.approx((a.x() + b.x()) / 2)
    assert (a.y() + b.y()) / 2 - middle.y() == pytest.approx(45.)
    assert velocity.x < 0 and velocity.y > 0
    for t in (seconds * .2, seconds * .5, seconds * .8):
        point, (speed, force) = sample(t)
        dt = .0001
        left, right = sample(t - dt)[0], sample(t + dt)[0]
        measured_v = (right - left) / (dt * 2)
        measured_a = (left + right - point * 2) / dt ** 2
        assert (speed.x, speed.y) == pytest.approx((measured_v.x(), measured_v.y()), abs=1.e-4)
        assert (force.x, force.y) == pytest.approx((measured_a.x(), measured_a.y()), abs=1.e-3)
    # A horizontal trip along the top row must not leave the window.
    for i in range(21):
        point, _ = glide_anchor(a, QPointF(30., 11.), i / 20, seconds)
        assert point.y() == 11.


def test_stopping_and_touching_down_release_the_pose(figure):
    a, b = QPointF(500., 15.), QPointF(200., 340.)
    figure.glide(a, b, .4, 3., base_scale=.36)
    figure.advance_frame(.10)
    moving = figure.motion_frame
    here = figure.robot.pos()
    assert moving.flight_phase == "travel" and moving.velocity.x < 0.
    figure.end_glide()
    figure.advance_frame(.10)
    assert figure.motion_frame.flight_phase != "travel" and figure.robot.pos() == here
    figure.glide(a, b, 1., 3., base_scale=.36)
    figure.advance_frame(.10)
    assert figure.robot.pos() == b and figure.motion_frame.flight_phase != "travel"


def test_visit_greets_once_and_only_confirms_a_successful_delivery(figure):
    response = ContactGestures(figure)
    figure.set_facing("left")
    response.greet(1.)
    assert figure.mode == "wave" and figure.facing.view == "auto"
    response.listen(True)
    assert figure.mode == "idle"
    response.listen(False)
    response.greet(4.)
    assert figure.mode == "idle"
    response.received(False)
    assert figure.mode != "thumbs_up"
    response.received(True)
    assert figure.mode == "thumbs_up"
    response.greet(18.)
    assert figure.mode == "wave"
