"""Public actor presentation commands preserve live controls and plane state."""

import os

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget
from shiboken6 import delete

from screph_character.presentation.host import PresentationHost
from screph_character.presentation.targets import WidgetTarget
from screph_character.robot_actor import RobotActor


@pytest.fixture
def presentation_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    source = QLineEdit("before", window)
    source.setGeometry(320, 130, 160, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    window.raise_()
    window.activateWindow()
    qtbot.waitExposed(window)
    qtbot.waitUntil(lambda: window.isActiveWindow())
    actor.place(QPointF(150, 500))
    yield window, actor, source
    actor.stop()


def assert_clean(actor, old_item=None, *, relaxed=True):
    assert not actor.presentation.busy
    assert actor.presentation.state == "idle"
    assert actor.presentation.item is None
    assert actor.presentation.recovery is None
    assert not actor.presentation.hosts
    assert not actor.presentation.hands.isVisible()
    assert not actor.robot.holding
    assert actor.robot.hand_angles == {}
    if relaxed:
        assert actor.robot.hands == {"l": "relaxed", "r": "relaxed"}
    assert actor.robot.scale() == pytest.approx(actor.character_scale)
    assert actor.presentation.zoom == 1
    if old_item is not None:
        assert old_item.scene() is None
        assert old_item.parentItem() is None
        assert not old_item.isVisible()


def test_depth_roundtrip_uses_visual_scale_without_resizing_collision_body(presentation_surface):
    window, actor, source = presentation_surface
    base_body = actor.body
    base_position = actor.motion.position
    assert actor.approach_viewer(hold=.2, scale=2.5)
    actor.advance_frame(2.05)
    assert actor.presentation.state == "hold"
    assert actor.robot.scale() > actor.character_scale
    assert actor.body is base_body and actor.motion.body is base_body
    assert actor.motion.position == base_position
    assert not actor.motion.busy
    actor.advance_frame(3)
    assert_clean(actor)
    assert actor.motion.position == base_position
    assert actor.robot.pos() == QPointF(base_position.x, base_position.y-actor.FOOT_Y*actor.character_scale)


def test_hiding_overlay_cancels_depth_without_a_target(presentation_surface):
    window, actor, source = presentation_surface
    assert actor.approach_viewer()
    actor.advance_frame(2.1)
    assert actor.robot.scale() > actor.character_scale
    actor.hide()
    assert_clean(actor)


def test_present_return_recomputes_destination_and_preserves_live_edits(presentation_surface):
    window, actor, source = presentation_surface
    parent = source.parentWidget()
    base_position = actor.motion.position
    assert actor.present_widget(source, hold=.3)
    item = actor.presentation.item
    actor.advance_frame(2.1)
    assert item.isVisible() and actor.robot.holding
    assert actor.robot.hands == {"l": "grip", "r": "grip"}
    source.setText("changed during flight")
    source.move(490, 180)
    source.resize(230, 48)
    target = WidgetTarget(source, actor)
    actor.advance_frame(1.499999)
    assert actor.presentation.state == "release"
    actual = actor.robot.mapRectToScene(item.rect)
    expected = target.scene_rect()
    for left, right in [(actual.x(), expected.x()), (actual.y(), expected.y()),
                        (actual.width(), expected.width()), (actual.height(), expected.height())]:
        assert left == pytest.approx(right, abs=.01)
    actor.advance_frame(1)
    assert_clean(actor, item)
    assert source.parentWidget() is parent
    assert source.text() == "changed during flight"
    assert source.geometry().getRect() == (490, 180, 230, 48)
    assert actor.motion.position == base_position


@pytest.mark.parametrize("interrupt", ["cancel", "command", "power", "hidden", "deleted", "host-hidden", "overlay-hidden", "stop", "replaced"])
def test_interruptions_remove_snapshot_and_reset_gripping_hands(presentation_surface, interrupt):
    window, actor, source = presentation_surface
    assert actor.present_widget(source)
    item = actor.presentation.item
    actor.advance_frame(2.1)
    assert actor.robot.holding
    if interrupt == "cancel":
        actor.cancel_presentation()
    elif interrupt == "command":
        actor.wave()
    elif interrupt == "power":
        actor.set_power(False)
    elif interrupt == "hidden":
        source.hide()
        actor.advance_frame(1/30)
    elif interrupt == "deleted":
        delete(source)
    elif interrupt == "host-hidden":
        window.hide()
    elif interrupt == "overlay-hidden":
        actor.hide()
    elif interrupt == "stop":
        actor.stop()
    else:
        assert actor.approach_viewer()
        assert item.scene() is None and item.parentItem() is None
        assert not actor.robot.holding
        actor.cancel_presentation()
    if interrupt in {"cancel", "command", "replaced"}:
        assert actor.presentation.busy and actor.presentation.state == "recover"
        actor.advance_frame(.7)
    assert_clean(actor, item, relaxed=interrupt != "command")


def test_snapshot_keeps_mouse_hit_testing_and_keyboard_on_source(presentation_surface, qtbot):
    window, actor, source = presentation_surface
    window.activateWindow()
    assert actor.present_widget(source)
    actor.advance_frame(2.1)
    item = actor.presentation.item
    assert item.acceptedMouseButtons() == Qt.MouseButton.NoButton
    assert actor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    qtbot.waitUntil(lambda: QApplication.widgetAt(source.mapToGlobal(source.rect().center())) is source)
    qtbot.mouseClick(source, Qt.MouseButton.LeftButton)
    source.selectAll()
    qtbot.keyClicks(source, "user typing")
    assert source.hasFocus() and source.text() == "user typing"
    actor.advance_frame(1/30)
    assert source.text() == "user typing" and source.hasFocus()
    actor.cancel_presentation()
    assert actor.presentation.state == "recover"
    actor.advance_frame(.7)
    assert_clean(actor, item)
    assert source.text() == "user typing" and source.hasFocus()


def test_push_moves_only_prepared_control_and_returns_without_clicks(presentation_surface, qtbot):
    window, actor, source = presentation_surface
    button = QPushButton("live button")
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    prepared = PresentationHost(button, window)
    prepared.setGeometry(380, 300, 200, 60)
    prepared.show()
    source.setFocus()
    qtbot.mouseMove(window, QPoint(800, 650))
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    resting = button.geometry()
    host_geometry = prepared.geometry()
    assert not actor.push_widget(source)
    assert actor.push_widget(button)
    actor.advance_frame(.8)
    assert prepared.busy and button.geometry() != resting
    assert prepared.geometry() == host_geometry
    assert clicks == [] and button.isEnabled()
    actor.advance_frame(3)
    assert_clean(actor)
    assert not prepared.busy and button.geometry() == resting
    assert prepared.geometry() == host_geometry and clicks == []


def test_collision_adapter_nudges_only_opted_in_control(presentation_surface, qtbot):
    window, actor, source = presentation_surface
    button = QPushButton("collision")
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    prepared = PresentationHost(button, window)
    prepared.setGeometry(400, 300, 160, 60)
    prepared.show()
    source.setFocus()
    qtbot.mouseMove(window, QPoint(800, 650))
    resting = button.geometry()
    source_rect = source.geometry()
    actor.presentation.collision(source, 1)
    assert source.geometry() == source_rect
    actor.presentation.collision(button, 1)
    assert prepared.busy and button.geometry() != resting
    actor.advance_frame(2)
    assert not prepared.busy and button.geometry() == resting


@pytest.mark.skipif(os.environ.get("QT_QPA_PLATFORM", "").lower() in {"offscreen", "minimal"},
                    reason="Native backing-store pixels require a visible desktop")
def test_enlarged_character_and_carried_item_leave_no_native_trails(qtbot):
    from PySide6.QtGui import QColor, QCursor, QPalette

    window = QWidget()
    window.resize(860, 650)
    palette = window.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#182630"))
    window.setPalette(palette)
    window.setAutoFillBackground(True)
    source = QPushButton("A real button", window)
    source.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    source.setGeometry(320, 110, 125, 32)
    qtbot.addWidget(window)
    window.show()
    window.raise_()
    window.activateWindow()
    qtbot.waitExposed(window)
    QCursor.setPos(window.mapToGlobal(QPoint(-30, -30)))
    qtbot.wait(100)  # Windows compositor, as in the existing native repaint regression.
    screen = window.screen()
    clean = screen.grabWindow(int(window.winId())).toImage()
    assert not clean.isNull()
    actor = RobotActor(window)
    actor.timer.stop()
    actor.place(QPointF(180, 490))
    actor.show()
    assert actor.present_widget(source, scale=2.5)
    for _ in range(66):
        actor.advance_frame(1/30)
        qtbot.wait(1)
    qtbot.wait(100)
    assert actor.presentation.item.isVisible() and actor.presentation.zoom > 1
    assert screen.grabWindow(int(window.winId())).toImage() != clean
    def assert_departed_pixels_clean():
        # Read the native screen buffer. QWidget.grab() could repaint and hide trails.
        image = screen.grabWindow(int(window.winId())).toImage()
        scale = image.width()/window.width()
        visible = [actor.robot.sceneBoundingRect().adjusted(-8, -8, 8, 8)]
        if actor.presentation.item is not None and actor.presentation.item.isVisible():
            visible.append(actor.presentation.item.sceneBoundingRect().adjusted(-8, -8, 8, 8))
        changed_inside = 0
        for y in range(image.height()):
            for x in range(image.width()):
                if image.pixel(x, y) == clean.pixel(x, y):
                    continue
                point = QPointF(x/scale, y/scale)
                assert any(rect.contains(point) for rect in visible), "Departed snapshot or limb left a native trail"
                changed_inside += 1
        assert changed_inside > 200, "The recovering/settled actor must remain visible"

    try:
        actor.cancel_presentation()
        actor.advance_frame(.2)
        assert actor.presentation.state == "recover"
        assert actor.presentation.item is None
        qtbot.wait(100)
        assert_departed_pixels_clean()
        actor.advance_frame(.5)
        assert_clean(actor)
        qtbot.wait(100)
        assert_departed_pixels_clean()
    finally:
        actor.stop()
