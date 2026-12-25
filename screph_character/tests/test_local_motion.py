"""The actor flies directly while observing nearby, live Qt contacts."""
import pytest

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QPushButton, QWidget

from screph_character.presentation.host import PresentationHost
from screph_character.robot_actor import RobotActor


@pytest.fixture
def stage(qtbot):
    host = QWidget()
    host.resize(1200, 720)
    qtbot.addWidget(host)
    wall = QPushButton("Middle control", host)
    wall.setObjectName("flightWall")
    wall.setGeometry(570, 150, 60, 480)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(160, 350))
    actor.advance_frame(0)
    yield host, wall, actor
    actor.stop()


def contacts(actor, action):
    return [record["interaction"] for record in actor.records
            if record.get("interaction", {}).get("action") == action]


def test_direct_flight_uses_only_local_queries_and_never_waits_for_wall(stage, monkeypatch):
    _, wall, actor = stage
    queries = []
    original = actor.world.snapshot_near

    def local(region):
        queries.append(region)
        return original(region)

    def full_scan():
        pytest.fail("Ordinary actor frames and fast travel must not request all UI objects")

    monkeypatch.setattr(actor.world, "snapshot_near", local)
    monkeypatch.setattr(actor.world, "snapshot", full_scan)
    goal = QPointF(1040, 350)
    initial_y = actor.motion.position.y
    assert actor.relocate_to(goal, seconds=.5, style="boost")
    for _ in range(15):
        actor.advance_frame(1/30)
        assert actor.motion.position.y == pytest.approx(initial_y)
    assert actor.relocation.phase == "reached"
    assert actor.robot.pos() == goal
    brush = contacts(actor, "brush")
    assert len(brush) == 1 and wall.objectName() in brush[0]["obstacle"]
    assert not contacts(actor, "brake")
    assert queries and max(region.width for region in queries) < 400
    assert not actor.motion.blocked


def test_teleport_does_not_touch_intermediate_control(stage, monkeypatch):
    _, _, actor = stage
    monkeypatch.setattr(actor.world, "snapshot", lambda: pytest.fail("No whole-window teleport scan"))
    goal = QPointF(1040, 350)
    assert actor.relocate_to(goal, seconds=.5, style="teleport")
    for _ in range(16):
        actor.advance_frame(1/30)
    assert actor.robot.pos() == goal
    assert actor.relocation.phase == "reached"
    assert contacts(actor, "brush") == []


def test_moving_nearby_control_contacts_idle_actor_but_distant_move_does_not(stage, monkeypatch):
    _, wall, actor = stage
    monkeypatch.setattr(actor.world, "snapshot", lambda: pytest.fail("No whole-window idle scan"))
    wall.move(850, 150)
    actor.advance_frame(.05)
    assert not contacts(actor, "bump")
    wall.move(140, 150)
    actor.advance_frame(.05)
    events = [entry["interaction"] for entry in actor.records if "interaction" in entry]
    assert any(event["action"] in {"bump", "head_bump", "stumble"}
               and wall.objectName() in event["obstacle"] for event in events)


def test_brushing_prepared_control_pushes_and_restores_without_clicking(stage, qtbot):
    host, wall, actor = stage
    wall.hide()
    control = QPushButton("Prepared control")
    control.setObjectName("pushOnFlight")
    prepared = PresentationHost(control, host)
    prepared.setGeometry(540, 306, 125, 74)
    prepared.show()
    qtbot.waitUntil(control.isVisible)
    clicks = []
    control.clicked.connect(lambda: clicks.append(True))
    assert actor.relocate_to(QPointF(1040, 350), seconds=.6, style="boost")
    peak = 0.
    for _ in range(72):
        actor.advance_frame(1/30)
        peak = max(peak, abs(prepared.offset.x()))
    assert peak > 1
    assert actor.relocation.phase == "reached"
    assert prepared.offset == QPointF()
    assert not prepared.busy and clicks == []
