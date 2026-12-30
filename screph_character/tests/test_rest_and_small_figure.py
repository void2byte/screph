"""A resting figure is repainted five times a second, an active one thirty; small details go first."""

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from screph_character import RobotActor, brand_robot, robot_actor
from screph_character.agent_effects import AgentEffectTarget

STEP = .033


class Clock:
    """The live timer's own clock, so that the test does not depend on a busy computer."""

    def __init__(self, actor, monkeypatch):
        self.actor, self.now, self.frames = actor, robot_actor.monotonic(), []
        monkeypatch.setattr(robot_actor, "monotonic", lambda: self.now)
        advance = actor.advance_frame
        monkeypatch.setattr(actor, "advance_frame", lambda seconds: (self.frames.append(seconds), advance(seconds)))

    def run(self, seconds):
        self.frames.clear()
        for _ in range(round(seconds / STEP)):
            self.now += STEP
            self.actor._poll()
        return len(self.frames) / seconds


@pytest.fixture
def live(qtbot, monkeypatch):
    actor = RobotActor(overlay=False, base_scale=.36, widget_surfaces=False)
    qtbot.addWidget(actor)
    actor.timer.stop()
    actor.resize(700, 500)
    actor.show()
    actor.place(QPointF(350., 200.))
    clock = Clock(actor, monkeypatch)
    clock.run(1.)
    yield actor, clock
    actor.stop()


def test_resting_figure_keeps_its_ambient_motion_at_five_frames(live):
    actor, clock = live
    before = actor.robot.time
    assert 4. <= clock.run(6.) <= 6.
    # The hover and the blinking keep their real speed.
    assert actor.robot.time - before == pytest.approx(6., abs=.25)


def test_direct_sample_of_a_resting_figure_is_never_skipped(live):
    actor, clock = live
    clock.run(.1)
    clock.frames.clear()
    clock.now += .01
    actor._tick()  # A demonstration needs the current pose before its press.
    assert len(clock.frames) == 1


ACTIONS = {
    "wave": lambda actor: actor.wave(1.),
    "flight": lambda actor: actor.walk_to(QPointF(350., 120.), speed=160),
    "relocate": lambda actor: actor.relocate_to(QPointF(120., 320.), seconds=.8),
    "emotion": lambda actor: actor.emotion("surprised", seconds=1.),
    "reaction": lambda actor: actor.react("success"),
    "turn": lambda actor: actor.set_facing("left"),
    "gaze": lambda actor: actor.look_at(lambda: QPointF(600., 100.), identity="target"),
    "light": lambda actor: actor.show_agent_effect("step", lambda: AgentEffectTarget("scan", QRectF(500, 60, 60, 60))),
    "power": lambda actor: actor.set_power(False),
}


@pytest.mark.parametrize("name", ACTIONS)
def test_action_starts_within_one_step_and_the_figure_rests_again(live, name):
    actor, clock = live
    clock.run(.1)  # The action begins between two rare frames.
    ACTIONS[name](actor)
    assert clock.run(.3) >= 29.
    # Skipped rest is not added to the first frame of the action.
    assert max(clock.frames) == pytest.approx(STEP, abs=.001)
    clock.run(6.)
    assert clock.run(3.) <= 6.


def test_pointing_follows_its_target_at_the_full_rate(live):
    actor, clock = live
    actor.point_at(lambda: QPointF(500., 200.), identity="target")
    clock.run(2.)
    assert clock.run(1.) >= 29.


def _figure(scale, *, detailed, monkeypatch, hand="relaxed"):
    monkeypatch.setattr(brand_robot, "SMALL_SCALE", 0. if detailed else .16)
    robot = brand_robot.BrandRobot()
    robot.pose(dict(la=140, ra=-20, lf=-24, rf=10, ll=120, rl=60, lk=-28, rk=28), {"l": "relaxed", "r": hand})
    robot.thrust, robot.time = .35, 1.
    side = round(320 * scale)
    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(side / 2, side / 2)
    painter.scale(scale, scale)
    robot.paint(painter, None)
    painter.end()
    return image


@pytest.mark.parametrize("hand", ("relaxed", "point", "wave", "thumbs_up", "peace"))
def test_small_figure_keeps_its_shape_and_a_large_one_every_detail(qapp, monkeypatch, hand):
    small, full = (_figure(.09, detailed=detailed, monkeypatch=monkeypatch, hand=hand) for detailed in (False, True))
    assert small != full
    pixels = [(small.pixelColor(x, y).lightness(), full.pixelColor(x, y).lightness())
              for y in range(small.height()) for x in range(small.width())]
    assert sum(abs(a - b) for a, b in pixels) / len(pixels) < 4.
    # The hand stays where it was: no missing or additional limb.
    assert sum((a < 235) != (b < 235) for a, b in pixels) < .03 * len(pixels)
    assert (_figure(.3, detailed=False, monkeypatch=monkeypatch, hand=hand)
            == _figure(.3, detailed=True, monkeypatch=monkeypatch, hand=hand))
