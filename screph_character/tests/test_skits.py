"""Every skit plays to its end beside any object and gives the figure back as it was."""
import math

import pytest
from PySide6.QtCore import QPointF, QRectF

from screph_character.demos.animation_eyes import look
from screph_character.demos.animation_pictures import BY_NAME, SAMPLES
from screph_character.presentation.recovery import PoseSample
from screph_character.skits import SKITS
from screph_character.skits.skit import FLOOR, Pose, Skit
from screph_character.tests.test_editor_actions import action_actor  # noqa: F401 - a fixture

RIGHT, LEFT = QRectF(60, -60, 140, 120), QRectF(-200, -60, 140, 120)


def beside(actor, area):
    """The area in scene coordinates, given from the place of the figure."""
    return area.translated(actor.robot.pos())


@pytest.mark.parametrize("area", (RIGHT, LEFT, QRectF(60, 10, 30, 24), QRectF(60, -190, 300, 300)),
                         ids=("right", "left", "small", "large"))
@pytest.mark.parametrize("name", SKITS)
def test_skit_plays_and_restores_the_figure(action_actor, name, area):  # noqa: F811
    _, actor, _ = action_actor
    home, area = PoseSample.capture(actor), beside(actor, area)
    assert actor.play_skit(name, lambda: area)
    assert actor.presentation.external is actor.skit
    drawn = False
    for _ in range(60):
        actor.advance_frame(SKITS[name].seconds / 60 + 1e-6)
        assert all(math.isfinite(value) for value in PoseSample.capture(actor).values.values())
        drawn |= any(layer.isVisible() for layer in actor.skit._layers)
    assert drawn and not actor.skit.busy and not actor.presentation.busy
    assert not any(layer.isVisible() for layer in actor.skit._layers)
    assert not actor.robot.holding and not actor.robot.hand_angles
    final = PoseSample.capture(actor)
    if name == "rabbit_hole":  # the only one that stays where it came out
        assert actor.rect().contains(actor.robot.pos().toPoint())
        home.values.update(x=final.values["x"], y=final.values["y"])
    assert final.values == pytest.approx(home.values) and final.hands == home.hands


@pytest.mark.parametrize("kind", SAMPLES)
def test_a_finding_chooses_its_skit(action_actor, kind):  # noqa: F811
    """The frames of the stand hold what they promise, and the skit plays with the real findings."""
    picture, frame = SAMPLES[kind]
    picture = BY_NAME[picture]
    lines = [(word, .9, [(x, y), (x + 260, y), (x + 260, y + 50), (x, y + 50)])
             for word, x, y in (("Valve", 230, 360), ("Status", 520, 360), ("Filter", 230, 460))]
    sight = look(picture.load(), QRectF(*picture.frames[frame]), lines if picture.reader else ())
    assert sight.kind == kind
    skit = next(skit for skit in SKITS.values() if skit.likes == kind)
    _, actor, _ = action_actor
    for area in (RIGHT, LEFT):
        area = beside(actor, area)
        assert actor.play_skit(skit.name, lambda: area, sight)
        before = None
        while actor.skit.busy:
            before = actor.robot.pos()
            actor.advance_frame(1 / 30)
            assert not actor.skit.busy or actor.skit._layers[0].isVisible() or actor.skit.elapsed < .1 or actor.skit.elapsed > 4
        assert (actor.robot.pos() - before).manhattanLength() < 3  # the end is not a jump


@pytest.mark.parametrize("lean", (0., 70.))
def test_small_figure_stands_where_the_full_one_would(action_actor, lean):  # noqa: F811
    class Far(Skit):
        name, seconds = "far", 4.

        def pose(self, t, place):
            pose = Pose(size=.5, x=20., y=-30., lean=lean)
            return pose

    _, actor, _ = action_actor
    home, area = actor.robot.pos(), beside(actor, RIGHT)
    actor.skit.start(Far(), lambda: area)
    for _ in range(45):
        actor.advance_frame(1 / 30)
    feet = (actor.robot.mapToScene(QPointF(0, FLOOR)) - home) / actor.character_scale
    assert (feet.x(), feet.y()) == pytest.approx((20, -30 + FLOOR), abs=.01)


def test_mirrored_props_stay_at_the_hands(action_actor):  # noqa: F811
    """The picture of a mirrored skit must not leave its mirror to the hands drawn after it."""
    from PySide6.QtGui import QImage, QPainter

    _, actor, _ = action_actor
    area = beside(actor, LEFT)
    actor.play_skit("hammer", lambda: area)
    actor.skit.seek(.5)
    actor.advance_frame(0.)
    layer = actor.skit._layers[1]
    image = QImage(4, 4, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    before = painter.transform()
    seen = []
    actor.robot.paint_hands = lambda painter: seen.append(painter.transform())
    layer.paint(painter, None)
    painter.end()
    assert seen[0].m11() * before.m11() > 0


def test_limb_travels_when_a_skit_moves_it_at_once(action_actor):  # noqa: F811
    class Snap(Skit):
        name, seconds = "snap", 4.

        def pose(self, t, place):
            pose = Pose()
            pose.angles["ra"] = -60. if t > 2. else 60.
            return pose

    _, actor, _ = action_actor
    area = beside(actor, RIGHT)
    actor.skit.start(Snap(), lambda: area)
    angles = []
    for _ in range(90):
        actor.advance_frame(1 / 30)
        angles.append(actor.robot.angles["ra"])
    assert max(abs(b - a) for a, b in zip(angles, angles[1:])) < 40
    assert angles[-1] == pytest.approx(-60)


def test_lost_object_and_cancel_end_the_skit(action_actor):  # noqa: F811
    _, actor, _ = action_actor
    area = [beside(actor, RIGHT)]
    actor.play_skit("net", lambda: area[0])
    actor.advance_frame(1.)
    area[0] = None
    actor.advance_frame(.03)
    assert not actor.skit.busy
    assert not actor.play_skit("net", lambda: None)
    area[0] = beside(actor, RIGHT)
    assert actor.play_skit("net", lambda: area[0])
    actor.advance_frame(1.)
    actor.cancel_skit()
    assert not actor.skit.busy and not any(layer.isVisible() for layer in actor.skit._layers)
