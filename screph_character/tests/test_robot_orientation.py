"""Independent gaze and smooth direction changes, without scaling the item."""
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage, QPainter

from screph_character.robot_orientation import FacingController
from screph_character.robot_projection import HeadProjection, YawProjection


@pytest.mark.parametrize("direction", [-1, 1])
def test_head_looks_over_shoulder_while_body_keeps_walking(direction):
    view = FacingController()
    for _ in range(110):
        view.advance(.05, action="walk", direction=direction)
    assert view.body_yaw*direction > .9
    assert abs(view.head_yaw) < .05
    for _ in range(60):
        view.advance(.05, action="walk", direction=direction)
    assert view.head_yaw*direction > .9


def test_turn_changes_continuously_and_head_can_face_viewer():
    view = FacingController(); view.set_view("right")
    for _ in range(40): view.advance(.05)
    assert view.body_yaw > .99 and view.head_yaw > .99
    view.set_view("left")
    body, head = view.advance(1/60)
    assert 0 < body < 1 and 0 < head < 1
    for _ in range(40): view.advance(.05)
    view.set_view("shoulder")
    for _ in range(40): view.advance(.05, direction=-1)
    assert view.body_yaw < -.99 and abs(view.head_yaw) < .001


def test_pointing_returns_to_exact_front_pose():
    view = FacingController(); view.set_view("right")
    for _ in range(40): view.advance(.05)
    for _ in range(20): view.advance(.05, command="point")
    assert view.body_yaw == 0
    assert abs(view.head_yaw) < .01


@pytest.mark.parametrize("view,sign", [("left", -1), ("right", 1)])
def test_profile_keeps_near_hand_animated_and_can_look_at_viewer(qtbot, view, sign):
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QWidget
    from screph_character.robot_actor import RobotActor
    host = QWidget(); host.resize(700, 420); qtbot.addWidget(host)
    actor = RobotActor(host); actor.timer.stop()
    host.show(); actor.show(); qtbot.waitExposed(host)
    actor.place(QPointF(330, 270)); actor.set_facing(view); actor.wave(seconds=8)
    for _ in range(40): actor.advance_frame(.05)
    assert actor.robot.body_yaw*sign > .99 and actor.robot.head_yaw*sign > .99
    assert actor.robot.hands[actor.robot.near_side] == "wave"
    before = actor.robot.finger_tip(actor.robot.near_side)
    actor.advance_frame(.13)
    assert (actor.robot.finger_tip(actor.robot.near_side)-before).manhattanLength() > 1
    actor.set_facing("shoulder")
    for _ in range(40): actor.advance_frame(.05)
    assert actor.robot.body_yaw*sign > .99 and abs(actor.robot.head_yaw) < .001
    assert actor.robot.scale() == pytest.approx(1/3)
    actor.stop()


def test_live_pointing_waits_for_front_turn_and_stays_exact(qtbot):
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QWidget
    from screph_character.robot_actor import RobotActor
    host = QWidget(); host.resize(700, 420); qtbot.addWidget(host)
    actor = RobotActor(host); actor.timer.stop()
    host.show(); actor.show(); qtbot.waitExposed(host)
    actor.place(QPointF(330, 270)); actor.set_facing("left")
    for _ in range(40): actor.advance_frame(.05)
    target = actor.robot.pos()+QPointF(-100, -50)*actor.robot.scale()
    actor.point_at(lambda: target)
    assert actor.busy
    for _ in range(30): actor.advance_frame(.05)
    assert actor.robot.body_yaw == 0 and not actor.busy
    assert (actor.robot.finger_tip("l")-target).manhattanLength() < .05
    actor.stop()


@pytest.mark.parametrize("yaw", [-1., -.38, 0., .38, 1.])
def test_neutral_pitch_preserves_existing_profile_geometry(yaw):
    head, previous = HeadProjection(yaw), YawProjection(yaw)
    for depth in (-13., 0., 13.):
        assert head.plane(depth) == previous.plane(depth)
    assert head.side(55, -118, -37, 13) == previous.side(55, -118, -37, 13)


@pytest.mark.parametrize("yaw,pitch", [(-.38, -22.), (.38, -22.), (-.38, 22.),
                                      (.38, 22.), (0., -22.), (0., 22.)])
def test_head_facets_share_neck_rotation_and_signed_depth(yaw, pitch):
    head = HeadProjection(yaw, pitch=pitch)
    assert head.point(0, -35) == QPointF(0, -35)
    for depth in (-13., 13.):
        for point in (QPointF(-55, -118), QPointF(55, -37), QPointF(0, -85)):
            mapped = head.plane(depth).map(point)
            expected = head.point(point.x(), point.y(), depth)
            assert (mapped-expected).manhattanLength() < 1e-10
    front = head.point(0, -35, 13)-head.point(0, -35)
    assert front.y()*pitch > 0
    assert front.x()*yaw >= 0
    # A visible depth facet distinguishes raising/lowering from planar scaling.
    cap = head.cap(55, -118, -37, 13).boundingRect()
    assert cap.height() > 9
    if pitch > 0:
        assert cap.center().y() < -105
    else:
        assert cap.center().y() > -45


@pytest.mark.parametrize("pitch", [-22., 22., -7., 7.])
def test_face_and_power_flare_render_with_the_same_pitched_plane(qapp, pitch):
    from dataclasses import replace
    from screph_character.brand_robot import BrandRobot

    class PlaneRecorder(QPainter):
        def __init__(self, image):
            super().__init__(image)
            self.planes = []

        def setTransform(self, transform, combine=False):
            self.planes.append(transform)
            super().setTransform(transform, combine)

    robot = BrandRobot()
    robot.head_yaw, robot.head_pitch = .38, pitch
    robot.power_frame = replace(robot.power_frame, flare_opacity=1., flare_width=40., flare_height=2.)
    image = QImage(500, 500, QImage.Format.Format_RGBA8888)
    image.fill(0)
    painter = PlaneRecorder(image)
    painter.translate(250, 250)
    robot._face(painter)
    robot._crt_flare(painter)
    painter.end()
    expected = HeadProjection(.38, pitch=pitch).plane(13)
    assert painter.planes == [expected, expected]
    assert expected.m22() < 1.
    assert expected.m21()*pitch < 0
