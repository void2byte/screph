"""Power state, independently visible CRT flare and vector paint bounds."""
from dataclasses import FrozenInstanceError

import pytest


from screph_character.robot_power import OFF, ON, PowerFrame, ScreenPower


def test_default_on_and_idempotent_requests():
    power = ScreenPower()
    assert power.state == "on" and power.powered and not power.busy
    assert power.frame == ON
    power.set_power(False)
    power.advance(.24)
    frame = power.frame
    power.set_power(False)
    assert power.frame == frame
    power.advance(.71)
    assert power.state == "off" and not power.powered and not power.busy
    assert power.frame == OFF
    with pytest.raises(FrozenInstanceError):
        power.frame.face_opacity = 1


def test_boot_dot_strip_screen_flash_and_character():
    power = ScreenPower(initially_on=False)
    power.set_power(True)
    power.advance(.13)
    assert power.frame.flare_width == 4 and power.frame.shell_opacity == 0
    power.advance(.17)
    assert power.frame.flare_width == pytest.approx(92)
    assert power.frame.flare_height == pytest.approx(3)
    power.advance(.24)
    assert power.frame.flare_width == 100 and power.frame.flare_height == 70
    assert not power.powered
    power.advance(.65)
    assert power.state == "on" and power.frame == ON


@pytest.mark.parametrize("initially_on,elapsed", [(True, .2), (True, .65), (False, .3), (False, .85)])
def test_mid_transition_reversal_is_continuous(initially_on, elapsed):
    power = ScreenPower(initially_on)
    power.set_power(not initially_on)
    power.advance(elapsed)
    current = power.frame
    power.set_power(initially_on)
    assert power.frame == current
    power.advance(1e-7)
    assert abs(power.frame.shell_opacity-current.shell_opacity) < 1e-9
    assert abs(power.frame.flare_opacity-current.flare_opacity) < 1e-9
    power.advance(2)
    assert power.frame == (ON if initially_on else OFF)


def test_cancelled_boot_never_materializes_a_previously_invisible_shell():
    power = ScreenPower(initially_on=False)
    power.set_power(True)
    power.advance(.30)
    power.set_power(False)
    for _ in range(100):
        power.advance(.01)
        assert power.frame.shell_opacity == 0
        assert power.frame.face_opacity == 0
    assert power.frame == OFF


def _render(robot):
    from PySide6.QtGui import QImage, QPainter
    image = QImage(420, 420, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(210, 200)
    robot.paint(painter, None)
    painter.end()
    return image


def test_off_has_no_pixels_and_final_dot_survives_shell(qapp):
    from screph_character.brand_robot import BrandRobot
    robot = BrandRobot()
    robot.thrust = 1.5
    robot.power_frame = OFF
    image = _render(robot)
    assert all(image.pixelColor(x, y).alpha() == 0 for y in range(420) for x in range(420))
    robot.power_frame = PowerFrame(0, 0, 4, 4, .95, .7)
    image = _render(robot)
    assert image.pixelColor(210, 122).alpha() > 200
    assert image.pixelColor(210, 210).alpha() == 0


@pytest.mark.parametrize("yaw,direction", [(-1, (0, 1)), (0, (0, 1)), (1, (0, 1)), (0, (1, 0)), (0, (-1, 0))])
def test_maximum_thrust_stays_inside_declared_bounds(qapp, yaw, direction):
    from PySide6.QtCore import QPointF
    from screph_character.brand_robot import BrandRobot
    robot = BrandRobot()
    robot.body_yaw = yaw
    robot.head_yaw = -yaw
    robot.thrust = 1.5
    robot.jet_vector = QPointF(*direction)
    image = _render(robot)
    bounds = robot.boundingRect().translated(210, 200).adjusted(-1, -1, 1, 1)
    outside = [(x, y) for y in range(420) for x in range(420)
               if not bounds.contains(QPointF(x, y)) and image.pixelColor(x, y).alpha()]
    assert not outside


def test_thrust_is_pulsed_and_zero_has_no_flame(qapp):
    from screph_character.brand_robot import BrandRobot
    robot = BrandRobot()
    idle = _render(robot)
    robot.thrust = 1
    a = _render(robot)
    robot.time = .09
    b = _render(robot)
    # Compare only below the nozzle, excluding the animated face.
    assert a.copy(120, 235, 180, 100) != idle.copy(120, 235, 180, 100)
    assert a.copy(120, 235, 180, 100) != b.copy(120, 235, 180, 100)
