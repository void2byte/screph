"""Public editor mouse pathway records and replays the exact normalized anchor."""
import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from screph_character.robot_actor import RobotActor


def test_editor_drag_records_path_replays_and_releases_clock(qtbot):
    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(200, 350))
    actor.set_editor_draggable(True)
    starts, finished = [], []
    actor.editorDragStarted.connect(starts.append)
    actor.editorDragFinished.connect(finished.append)
    viewport = actor.viewport()
    start = actor.mapFromScene(actor.robot.pos())
    end = actor.mapFromScene(QPointF(480, 250))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(viewport, pos=actor.mapFromScene(QPointF(310, 300)))
    actor.advance_frame(.1)
    qtbot.mouseMove(viewport, pos=end)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    assert len(starts) == len(finished) == 1
    path = finished[0]
    assert len(path) >= 3
    assert path[0] == pytest.approx((.25, 350/600))
    assert path[-1] == pytest.approx((.6, 250/600))
    assert actor.presenter_position == pytest.approx(path[-1])
    assert actor.presentation.external is None
    assert actor.replay_presenter_path(path, seconds=.6)
    assert actor.busy
    actor.advance_frame(.3)
    assert actor.presenter_position == pytest.approx(path[(len(path)-1)//2])
    actor.advance_frame(.3)
    assert actor.presenter_position == pytest.approx(path[-1])
    assert not actor.editor_drag.busy and not actor.presentation.busy
    assert actor.editor_position_owned
    for _ in range(20):
        actor.advance_frame(.1)
    assert actor.presenter_position == pytest.approx(path[-1])
    actor.clear_editor_position()
    assert not actor.editor_position_owned
    actor.set_editor_draggable(False)
    assert actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    actor.stop()


def test_companion_drives_editor_zoom_while_scenario_clock_is_paused(qtbot, monkeypatch):
    import screph_character.demos.companion as companion_module
    from PySide6.QtWidgets import QLineEdit
    from screph_character.presentation.zoom import ElementZoom
    from screph_character.tests.test_demonstration_integration import WaitingDemo

    wall = [0.]
    monkeypatch.setattr(companion_module, "monotonic", lambda: wall[0])
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    source = QLineEdit("Target", host)
    source.setGeometry(300, 180, 160, 36)
    host.show()
    qtbot.waitExposed(host)
    execution = WaitingDemo(host, parameters={})
    companion = companion_module.attach_character(execution)
    companion.timer.stop()
    execution.start()
    for _ in range(30):
        wall[0] += .1
        companion._tick()
    actor = companion.director.actor
    assert actor.power.powered and not actor.power.busy
    execution.clock.pause()
    elapsed = companion._elapsed
    zoom = ElementZoom(host, actor)
    assert zoom.start(source, seconds=.1, hold_seconds=.1)
    for _ in range(20):
        wall[0] += .1
        companion._tick()
    assert not zoom.busy and companion._elapsed == elapsed
    assert not companion._closed
    zoom.close()
    assert actor.replay_presenter_path([(.25, .5), (.7, .4)], seconds=.2)
    for _ in range(3):
        wall[0] += .1
        companion._tick()
    assert actor.editor_position_owned and actor.presenter_position == pytest.approx((.7, .4))
    execution.clock.resume()
    for _ in range(30):
        wall[0] += .1
        companion._tick()
    assert actor.presenter_position == pytest.approx((.7, .4))
    assert not companion.activity.records
    execution._finish()


def test_presenter_replay_host_hide_cancels_without_late_clock(qtbot):
    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    assert actor.replay_presenter_path([(.3, .5), (.6, .3)], seconds=1.)
    actor.advance_frame(.2)
    position = QPointF(actor.robot.pos())
    host.hide()
    assert not actor.editor_drag.busy and actor.presentation.external is None
    assert actor.robot.pos() == position
    with pytest.raises(ValueError):
        actor.replay_presenter_path([(.2, float("nan"))])
    actor.stop()


def test_editor_overlay_keeps_buttons_and_ctrl_wheel_target_discoverable(qtbot):
    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    button = QPushButton("Ordinary input", host)
    button.setGeometry(500, 140, 200, 60)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    host.raise_()
    host.activateWindow()
    qtbot.waitExposed(host)
    actor.place(QPointF(200, 350))
    actor.set_editor_draggable(True)
    assert actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    global_point = button.mapToGlobal(button.rect().center())
    target = QApplication.widgetAt(global_point)
    assert target is button
    clicks, wheels = [], []
    button.clicked.connect(lambda: clicks.append(True))

    class WheelObserver(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Wheel:
                wheels.append((watched, event.modifiers(), event.angleDelta().y()))
            return False

    observer = WheelObserver(button)
    button.installEventFilter(observer)
    qtbot.mouseClick(target, Qt.MouseButton.LeftButton)
    wheel = QWheelEvent(QPointF(button.rect().center()), QPointF(global_point), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(target, wheel)
    assert clicks == [True]
    assert wheels == [(button, Qt.KeyboardModifier.ControlModifier, 120)]
    assert not actor.editor_drag.busy and not actor.editor_position_owned
    actor.stop()


def test_editor_authoring_guard_excludes_scenario_press_but_accepts_user_drag(qtbot):
    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    button = QPushButton("Scenario control beneath character", host)
    button.setGeometry(160, 310, 160, 80)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    host.raise_()
    host.activateWindow()
    qtbot.waitExposed(host)
    assert actor.replay_presenter_path([(.25, 350/600)], seconds=.1)
    actor.advance_frame(.1)
    scripted = [True]
    actor.set_editor_draggable(True, authoring_guard=lambda: not scripted[0])
    clicks, starts = [], []
    button.clicked.connect(lambda: clicks.append(True))
    actor.editorDragStarted.connect(starts.append)
    point = QPoint(40, 40)
    assert QApplication.widgetAt(button.mapToGlobal(point)) is button
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton, pos=point)
    assert clicks == [True] and starts == []
    scripted[0] = False
    qtbot.mousePress(button, Qt.MouseButton.LeftButton, pos=point)
    assert len(starts) == 1 and actor.editor_drag.state == "dragging"
    qtbot.mouseMove(host, pos=QPoint(360, 260))
    qtbot.mouseRelease(host, Qt.MouseButton.LeftButton, pos=QPoint(360, 260))
    assert actor.presenter_position == pytest.approx((360/800, 260/600))
    assert clicks == [True] and actor.editor_position_owned
    assert QWidget.mouseGrabber() is None
    actor.stop()
