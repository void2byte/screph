"""Automatic reactions, dynamic Qt geometry, input pass-through and tiny scale."""

import pytest


from screph_character.robot_interactions import Body, MotionEngine, Obstacle, Point, Rect, World
from screph_character.robot_interactions.geometry import colliding, inside


BODY = Body(116/3, 220/3)
BOUNDS = Rect(0, 0, 640, 420)


def run_until_rest(engine, world, *, limit=1600):
    events = engine.drain_events()
    for _ in range(limit):
        frame = engine.advance(.02, world)
        events += engine.drain_events()
        assert inside(frame.position, engine.body, world.bounds, crouched=frame.crouched)
        assert not colliding(frame.position, engine.body, world, crouched=frame.crouched)
        if not engine.busy:
            return events
    pytest.fail("Motion did not finish; possible repeated collision/replan loop")


@pytest.mark.parametrize("action,rect", [
    ("step_over", Rect(280, 288, 316, 304)),
    ("hop_over", Rect(280, 260, 338, 304)),
    ("duck_under", Rect(275, 215, 350, 250)),
    ("detour", Rect(270, 180, 405, 310)),
])
def test_engine_executes_clear_route_and_finishes(action, rect):
    world = World(BOUNDS, (Obstacle("control", rect),), 1)
    engine = MotionEngine(BODY, Point(100, 300))
    engine.request_move(Point(540, 300), world, speed=200)
    events = run_until_rest(engine, world)
    assert action in {event["action"] for event in events}
    assert engine.reached and engine.position == Point(540, 300)


@pytest.mark.parametrize("expected,offset,height", [("stumble", -8, 12), ("bump", -52, 42), ("head_bump", -70, 11)])
def test_new_widget_contact_reacts_recovers_and_resumes(expected, offset, height):
    clear = World(BOUNDS, (), 1)
    engine = MotionEngine(BODY, Point(180, 300))
    engine.request_move(Point(500, 300), clear, speed=150)
    engine.advance(.06, clear)
    feet = engine.position
    obstacle = Obstacle("popup", Rect(feet.x-4, feet.y+offset, feet.x+28, feet.y+offset+height))
    changed = World(BOUNDS, (obstacle,), 2)
    engine.advance(.02, changed)
    events = run_until_rest(engine, changed)
    names = [event["action"] for event in events]
    assert expected in names and "recover" in names
    assert names.count(expected) == 1
    assert engine.reached


def test_late_obstacle_brakes_before_contact():
    clear = World(BOUNDS, (), 1)
    engine = MotionEngine(BODY, Point(150, 300))
    engine.request_move(Point(520, 300), clear, speed=200)
    engine.advance(.1, clear)
    x = engine.position.x+BODY.half_width+5
    world = World(BOUNDS, (Obstacle("late", Rect(x, 240, x+50, 304)),), 2)
    engine.advance(.02, world)
    events = run_until_rest(engine, world)
    assert "brake" in [event["action"] for event in events]
    assert not {"bump", "stumble", "head_bump"} & {event["action"] for event in events}


def test_blocked_path_waits_then_resumes_after_hide():
    closed = World(BOUNDS, (Obstacle("wall", Rect(290, 0, 330, 420)),), 1)
    engine = MotionEngine(BODY, Point(100, 300))
    engine.request_move(Point(520, 300), closed)
    assert engine.blocked and not engine.busy and not engine.reached
    events = run_until_rest(engine, World(BOUNDS, (), 2))
    assert "replan" in {event["action"] for event in events}
    assert engine.position == Point(520, 300) and engine.reached


def test_edge_balance_occurs_at_the_edge_not_at_departure():
    world = World(BOUNDS, (), 1)
    engine = MotionEngine(BODY, Point(100, 300))
    engine.request_move(Point(900, 300), world, speed=220)
    events = run_until_rest(engine, world)
    edge = [event for event in events if event["action"] == "edge_balance"]
    assert len(edge) == 1
    assert edge[0]["feet"][0] == pytest.approx(BOUNDS.right-BODY.half_width, abs=.001)
    assert engine.reached


def test_host_resize_keeps_actor_inside_and_can_cancel():
    engine = MotionEngine(BODY, Point(600, 395))
    world = World(Rect(0, 0, 400, 300), (), 2)
    engine.advance(.02, world)
    assert inside(engine.position, BODY, world.bounds)
    assert engine.frame.action == "edge_balance"
    engine.stop()
    engine.advance(.5, world)
    assert not engine.busy


@pytest.mark.parametrize("change", ["geometry", "press", "new_goal"])
def test_change_mid_duck_does_not_stand_into_ceiling(change):
    roof = Obstacle("roof", Rect(275, 215, 350, 250))
    world = World(BOUNDS, (roof,), 1)
    engine = MotionEngine(BODY, Point(100, 300))
    engine.request_move(Point(540, 300), world, speed=200)
    for _ in range(200):
        frame = engine.advance(.02, world)
        if frame.crouched and frame.position.x > 290:
            break
    assert frame.crouched and colliding(frame.position, BODY, world)
    if change == "geometry":
        world = World(BOUNDS, (roof, Obstacle("unrelated", Rect(50, 20, 110, 50))), 2)
    elif change == "press":
        engine.notify_press("roof", world)
        assert engine.frame.action == "yield" and engine.frame.crouched
    else:
        engine.request_move(Point(500, 300), world)
    run_until_rest(engine, world)
    assert engine.reached and not engine.frame.crouched


def test_widget_inventory_tracks_actual_geometry_hide_and_delete(qtbot):
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QLabel, QPushButton, QWidget
    from shiboken6 import isValid
    from screph_character.robot_actor import RobotActor
    host = QWidget(); host.resize(650, 360); qtbot.addWidget(host)
    button = QPushButton("Obstacle", host); button.setObjectName("actualButton")
    button.setGeometry(250, 220, 120, 34)
    decoration = QLabel("Decoration", host); decoration.setGeometry(250, 120, 150, 30)
    actor = RobotActor(host); actor.place(QPointF(90, 260))
    host.show(); actor.show(); qtbot.waitExposed(host)
    world = actor.world.snapshot()
    assert len(world.obstacles) == 1
    assert world.obstacles[0].rect.left == 250
    button.move(320, 210)
    updated = actor.world.snapshot()
    assert updated.revision > world.revision
    assert updated.obstacles[0].rect.left == 320
    button.hide()
    assert not actor.world.snapshot().obstacles
    button.show(); button.deleteLater()
    qtbot.waitUntil(lambda: not isValid(button))
    assert not actor.world.snapshot().obstacles
    actor.stop()


def test_overlay_does_not_swallow_control_click_and_yields(qtbot):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QPushButton, QWidget
    from screph_character.robot_actor import RobotActor
    host = QWidget(); host.resize(650, 360); qtbot.addWidget(host)
    button = QPushButton("Click me", host); button.setGeometry(210, 255, 100, 34)
    actor = RobotActor(host); host.show(); actor.show(); qtbot.waitExposed(host)
    actor.place(QPointF(180, 270))
    seen = []
    actor.interactionChanged.connect(lambda name, key: seen.append(name))
    with qtbot.waitSignal(button.clicked):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "yield" in seen)
    assert actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert actor.robot.scale() == pytest.approx(1/3)
    actor.stop()


def test_scrollbar_thumb_moves_but_track_does_not_seal_the_window(qtbot):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtWidgets import QScrollBar, QWidget
    from screph_character.robot_actor import RobotActor
    host = QWidget(); host.resize(650, 360); qtbot.addWidget(host)
    bar = QScrollBar(Qt.Orientation.Vertical, host)
    bar.setGeometry(300, 0, 18, 360); bar.setRange(0, 100); bar.setPageStep(10)
    actor = RobotActor(host); host.show(); actor.show(); qtbot.waitExposed(host)
    world = actor.world.snapshot()
    assert len(world.obstacles) == 1 and world.obstacles[0].rect.height < 100
    actor.place(QPointF(150, 260)); actor.walk_to(QPointF(500, 260))
    assert not actor.motion.blocked
    bar.setValue(100); bar.repaint()
    updated = actor.world.snapshot()
    assert updated.obstacles[0].rect.top > world.obstacles[0].rect.top
    actor.stop()


def test_expanding_checkboxes_and_readonly_output_leave_empty_space_passable(qtbot):
    from PySide6.QtWidgets import QCheckBox, QPlainTextEdit, QWidget
    from screph_character.robot_actor import RobotActor
    host = QWidget(); host.resize(650, 360); qtbot.addWidget(host)
    check = QCheckBox("Short label", host); check.setGeometry(80, 110, 560, 24)
    output = QPlainTextEdit(host); output.setReadOnly(True); output.setGeometry(80, 190, 560, 130)
    actor = RobotActor(host); host.show(); actor.show(); qtbot.waitExposed(host)
    world = actor.world.snapshot()
    assert len(world.obstacles) == 1
    assert world.obstacles[0].rect.right < 300
    assert not world.obstacles[0].rect.contains(Point(550, 120))
    output.setProperty("robotObstacle", True)
    assert len(actor.world.snapshot().obstacles) == 2
    actor.stop()


def test_playground_is_three_times_smaller_and_automatic_scenes(qtbot):
    from PySide6.QtCore import QPointF
    from screph_character.demos.interaction_playground import InteractionArena
    arena = InteractionArena(); arena.resize(850, 390); qtbot.addWidget(arena)
    arena.show(); qtbot.waitExposed(arena)
    arena.timer.stop(); arena.actor.timer.stop(); arena.auto_walk = False
    assert arena.actor.robot.scale() == pytest.approx(1.65/3)
    expected = {"mixed":"step_over", "step":"step_over", "hop":"hop_over", "detour":"detour", "duck":"duck_under",
                "brake":"brake", "bump":"bump", "stumble":"stumble", "head":"head_bump",
                "blocked":"blocked", "edge":"edge_balance", "press":"yield"}
    for scene, action in expected.items():
        arena.set_scene(scene)
        for _ in range(900):
            arena.advance_scene(1/60)
            arena.actor.advance_frame(1/60)
            drawn_feet = arena.actor.robot.mapToScene(QPointF(0, arena.actor.FOOT_Y))
            feet = arena.actor.motion.position
            assert drawn_feet.x() == pytest.approx(feet.x)
            assert drawn_feet.y() == pytest.approx(feet.y)
            if not arena.scene_running:
                break
        assert not arena.scene_running, (scene, arena.actor.motion.frame)
        assert action in {event["action"] for event in arena.events}, (scene, arena.events)
    arena.close()


def test_minimum_preview_keeps_manual_selection_and_auto_walk_in_sync(qtbot):
    from PySide6.QtCore import QPoint, Qt
    from screph_character.demos.preview import Playground
    window = Playground(); qtbot.addWidget(window)
    window.resize(window.minimumSize()); window.show(); qtbot.waitExposed(window)
    qtbot.wait(130)  # The preview's one-shot initial scene setup.
    assert not window.actor.motion.blocked
    window._show_all()
    assert window.arena.showcase and not window.auto_walk.isChecked()
    window.scene_combo.setCurrentIndex(window.scene_combo.findData("duck"))
    assert window.arena.scene_key == "duck" and not window.arena.showcase
    window.auto_walk.setChecked(True)
    qtbot.mouseClick(window.arena, Qt.MouseButton.LeftButton, pos=QPoint(100, 200))
    assert not window.auto_walk.isChecked() and not window.arena.auto_walk
    window.close()
