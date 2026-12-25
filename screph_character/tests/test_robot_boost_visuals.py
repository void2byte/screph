"""Deterministic boost pose, visible fire and graphics-item paint bounds."""
from dataclasses import replace

import pytest

from screph_character.robot_flight import flight_pose
from screph_character.robot_interactions import MotionFrame, Point


@pytest.mark.parametrize("direction", [-1., 1.])
def test_boost_has_horizontal_cruise_smooth_endpoints_and_braking_inertia(direction):
    frame = MotionFrame(Point(0., 0.), action="boost", progress=.5,
                        direction=direction, airborne=True,
                        velocity=Point(900.*direction, 0.), thrust=2.4)
    cruise = flight_pose(frame, .2)
    assert cruise.lean == 90.*direction
    assert all(cruise.angles[side+"a"] < -70 for side in ("l", "r"))
    start = flight_pose(replace(frame, progress=0.), .2)
    end = flight_pose(replace(frame, progress=1.), .2)
    assert start.lean == end.lean == 0.
    assert start.angles == end.angles
    near_start = flight_pose(replace(frame, progress=.00001), .2)
    near_end = flight_pose(replace(frame, progress=.99999), .2)
    assert abs(near_start.lean) < .00001
    assert abs(near_end.lean) < .00001
    brake = flight_pose(replace(frame, acceleration=Point(-1400.*direction, 0.)), .2)
    assert brake.angles["lk"] < cruise.angles["lk"]-20
    assert brake.angles["rk"] > cruise.angles["rk"]+20
    assert brake.angles["la"] > cruise.angles["la"]+20


def test_vertical_boost_pose_remains_upright_with_streamlined_limbs():
    frame = MotionFrame(Point(0., 0.), action="boost", progress=.5,
                        airborne=True, velocity=Point(0., -900.),
                        thrust=2.4, boost_lean=0.)
    pose = flight_pose(frame, .2)
    assert pose.lean == 0.
    assert all(pose.angles[side+"a"] < -70 for side in ("l", "r"))
    assert pose.hands == {"l": "fist", "r": "fist"}


def _render(robot):
    from PySide6.QtGui import QImage, QPainter
    image = QImage(800, 800, QImage.Format.Format_RGBA8888)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(400, 400)
    robot.paint(painter, None)
    painter.end()
    return image


@pytest.mark.parametrize("yaw,direction,level", [
    (-1., (0, 1), 1.), (0., (0, 1), 1.), (1., (0, 1), 1.),
    (-1., (1, 0), 1.), (1., (-1, 0), 1.),
    (-1., (-1, -1), 1.), (1., (1, -1), 1.),
    (0., (0, 1), .01), (0., (0, 1), .5),
])
def test_boost_flame_and_tail_sparks_stay_inside_declared_bounds(qapp, yaw, direction, level):
    from PySide6.QtCore import QPointF, QRectF
    from screph_character.brand_robot import BrandRobot
    robot = BrandRobot()
    robot.set_boost_level(level)
    robot.body_yaw, robot.head_yaw = yaw, -yaw
    robot.jet_vector = QPointF(*direction)
    robot.thrust = 2.4
    for seconds in (0., .07, .28):
        robot.time = seconds
        image = _render(robot)
        alpha = bytes(image.constBits())[3::4]
        pixels = [index for index, value in enumerate(alpha) if value]
        xs, ys = [i % 800 for i in pixels], [i // 800 for i in pixels]
        painted = QRectF(min(xs)-400, min(ys)-400,
                         max(xs)-min(xs)+1, max(ys)-min(ys)+1)
        assert robot.boundingRect().contains(painted)


def test_boost_is_long_warm_fire_with_deterministic_frame_and_restored_geometry(qapp):
    from PySide6.QtCore import QRectF
    from PySide6.QtWidgets import QGraphicsScene
    from screph_character.brand_robot import BrandRobot
    robot = BrandRobot()
    scene = QGraphicsScene()
    scene.addItem(robot)
    ordinary_bounds = QRectF(robot.boundingRect())
    robot.thrust = 2.4
    blue = _render(robot)
    robot.set_boost_level(1.)
    assert scene.itemsBoundingRect() == robot.boundingRect()
    assert robot.boundingRect().height() > ordinary_bounds.height()*2
    fire = _render(robot)
    assert fire == _render(robot)
    # This sample lies beyond ordinary exhaust and the character's feet.
    tail = [fire.pixelColor(x, y) for y in range(525, 620) for x in range(350, 450)]
    assert sum(c.alpha() > 120 and c.red() > 230 and c.green() < 190
               and c.blue() < 80 for c in tail) > 200
    assert all(blue.pixelColor(x, y).alpha() == 0
               for y in range(525, 620) for x in range(350, 450))
    robot.time = .07
    assert _render(robot).copy(350, 440, 100, 260) != fire.copy(350, 440, 100, 260)
    robot.set_boost_level(0.)
    assert robot.boundingRect() == ordinary_bounds
    assert scene.itemsBoundingRect() == ordinary_bounds
