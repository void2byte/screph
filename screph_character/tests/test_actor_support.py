"""RobotActor follows real scrolling supports without operating their controls."""
import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF
from PySide6.QtWidgets import QFrame, QLineEdit, QPushButton, QScrollArea, QWidget

from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.geometry import Point


@pytest.fixture
def scrolling_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    scroll = QScrollArea(window)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setGeometry(100, 80, 500, 480)
    content = QWidget()
    content.resize(470, 1000)
    button = QPushButton("Platform", content)
    button.setObjectName("supportPlatform")
    button.setGeometry(100, 300, 240, 40)
    scroll.setWidget(content)
    source = QLineEdit("Presentation source", window)
    source.setGeometry(680, 100, 180, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    scroll.verticalScrollBar().setValue(50)
    yield actor, scroll, button, source, clicks
    actor.stop()


def platform_feet(actor, button):
    local = actor.viewport().mapFromGlobal(
        button.mapToGlobal(QPoint(button.width() // 2, 0)))
    point = actor.mapToScene(local)
    return Point(point.x(), point.y())


def anchor(actor, feet):
    return QPointF(feet.x, feet.y - actor.FOOT_Y * actor.character_scale)


def stand_on_platform(actor, button):
    feet = platform_feet(actor, button)
    actor.place(anchor(actor, feet))
    actor.advance_frame(.05)
    assert actor.support.landing is not None
    assert actor.support.landing.widget is button
    assert actor.support.frame.phase == "standing"
    assert actor.motion.position == feet
    assert actor.robot.pos() == anchor(actor, feet)
    assert actor.robot.thrust == 0
    assert not actor.motion_frame.airborne
    return feet


def assert_hover(actor):
    assert actor.support.landing is None
    assert actor.support.frame.phase == "hover"
    assert actor.motion_frame.airborne
    assert actor.motion_frame.flight_phase == "hover"
    assert actor.robot.thrust > 0


def test_scrolling_platform_carries_actor_and_has_short_start_responses(scrolling_surface):
    actor, scroll, button, _, clicks = scrolling_surface
    original_geometry = button.geometry()
    stand_on_platform(actor, button)
    scroll.verticalScrollBar().setValue(70)  # The visible platform moves upward.
    actor.advance_frame(.05)
    raised = platform_feet(actor, button)
    assert actor.motion.position == raised
    assert actor.robot.pos() == anchor(actor, raised)
    assert actor.support.frame.phase == "compress"
    assert actor.support.frame.squash < 1
    assert actor.support.frame.knee > 0
    assert actor.robot.transform().m22() < 1
    assert actor.robot.thrust == 0
    actor.advance_frame(.3)
    assert actor.support.frame.phase == "standing"

    scroll.verticalScrollBar().setValue(40)  # A downward start lifts the feet briefly.
    actor.advance_frame(.09)
    lowered = platform_feet(actor, button)
    assert actor.support.frame.phase == "bounce"
    assert actor.motion.position.x == lowered.x
    assert actor.motion.position.y < lowered.y
    assert actor.motion_frame.airborne
    assert actor.robot.thrust > 0
    actor.advance_frame(.4)
    assert actor.motion.position == lowered
    assert actor.robot.pos() == anchor(actor, lowered)
    assert actor.support.frame.phase == "standing"
    assert actor.robot.thrust == 0
    assert not actor.motion_frame.airborne
    assert button.geometry() == original_geometry
    assert clicks == []


@pytest.mark.parametrize("loss", ["hidden", "deleted"])
def test_losing_real_platform_transitions_to_hover(scrolling_surface, loss):
    actor, _, button, _, clicks = scrolling_surface
    feet = stand_on_platform(actor, button)
    if loss == "hidden":
        button.hide()
    else:
        button.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    actor.advance_frame(.05)
    assert_hover(actor)
    assert actor.motion.position == feet
    assert clicks == []


def test_free_placement_detaches_platform_and_hovers(scrolling_surface):
    actor, scroll, button, _, clicks = scrolling_surface
    stand_on_platform(actor, button)
    free = Point(750, 400)
    actor.place(anchor(actor, free))
    actor.advance_frame(.05)
    assert_hover(actor)
    scroll.verticalScrollBar().setValue(100)
    actor.advance_frame(.1)
    assert actor.motion.position == free
    assert_hover(actor)
    assert clicks == []


def test_explicit_relocation_releases_old_support_without_snapback(scrolling_surface):
    actor, scroll, button, _, clicks = scrolling_surface
    stand_on_platform(actor, button)
    destination = Point(750, 400)
    assert actor.relocate_to(anchor(actor, destination), seconds=.4, style="teleport")
    actor.advance_frame(.05)
    assert actor.support.landing is None
    scroll.verticalScrollBar().setValue(30)
    actor.advance_frame(.4)
    assert not actor.relocation.active
    actor.advance_frame(.05)
    assert actor.motion.position == destination
    assert actor.robot.pos() == anchor(actor, destination)
    assert_hover(actor)
    scroll.verticalScrollBar().setValue(70)
    actor.advance_frame(.1)
    assert actor.motion.position == destination
    assert clicks == []


def test_presentation_releases_support_and_preserves_its_own_plane_home(scrolling_surface):
    actor, scroll, button, source, clicks = scrolling_surface
    home = stand_on_platform(actor, button)
    source_geometry = source.geometry()
    assert actor.present_widget(source, hold=.1, scale=1.4)
    actor.advance_frame(.05)
    assert actor.presentation.busy
    assert actor.support.landing is None
    scroll.verticalScrollBar().setValue(30)  # Move old support away beneath plane home.
    actor.advance_frame(.1)
    assert actor.presentation.busy
    assert actor.motion.position == home
    assert actor.motion.position != platform_feet(actor, button)
    actor.advance_frame(6.)
    assert not actor.presentation.busy
    actor.advance_frame(.05)
    assert actor.motion.position == home
    assert_hover(actor)
    assert source.geometry() == source_geometry
    assert source.text() == "Presentation source"
    assert clicks == []


def test_stop_releases_support_and_its_existing_timer(scrolling_surface):
    actor, _, button, _, clicks = scrolling_surface
    stand_on_platform(actor, button)
    actor.stop()
    assert actor.support.landing is None
    assert not actor.support.frame.owns_position
    assert actor.support.frame.thrust == 0
    assert not actor.timer.isActive()
    assert not actor.motion.busy
    assert not actor.isVisible()
    assert actor.world._app is None
    assert clicks == []
