"""Finite expression ownership composes with rig, pointing and playback clocks."""

from dataclasses import replace
import math

import pytest
from PySide6.QtCore import QPointF, QUrl
from PySide6.QtGui import QImage, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QLineEdit, QWidget
from shiboken6 import delete

from screph_character.brand_robot import BrandRobot
from screph_character.expression import ExpressionController
from screph_character.lip_sync import MouthPose
from screph_character.robot_actor import RobotActor
from screph_character.tests.test_lip_sync import voice_sample, write_wav


FACE_FIELDS = (
    "eye_scale", "eye_open", "brow_alpha", "brow_left_y", "brow_right_y",
    "brow_left_slope", "brow_right_slope", "mouth_width", "mouth_height", "smile",
)


def face(frame):
    return tuple(getattr(frame, name) for name in FACE_FIELDS)


def assert_no_transient(frame):
    assert (frame.head_bob, frame.head_yaw, frame.head_tilt, frame.gesture_weight) == (0, 0, 0, 0)


def advance(actor, seconds):
    remaining = seconds
    while remaining > 1e-10:
        step = min(1/60, remaining)
        actor.advance_frame(step)
        remaining -= step


@pytest.mark.parametrize("emotion", ["happy", "curious", "sleepy"])
def test_manual_face_has_intermediate_weights_and_expires(emotion):
    controller = ExpressionController()
    baseline = face(controller.frame)
    reference = ExpressionController()
    reference.set_manual(emotion, seconds=2)
    target = face(reference.advance(.3))
    assert target != baseline

    controller.set_manual(emotion, seconds=.6)
    assert face(controller.frame) == baseline
    middle = face(controller.advance(.09))
    assert middle != baseline and middle != target
    for start, value, end in zip(baseline, middle, target):
        assert min(start, end)-1e-9 <= value <= max(start, end)+1e-9
        if abs(start-end) > 1e-6:
            assert min(start, end) < value < max(start, end)
    assert face(controller.advance(.2)) == pytest.approx(target)
    settled = controller.advance(1)
    assert face(settled) == pytest.approx(baseline)
    assert all(math.isfinite(value) for value in face(settled))
    assert not controller.busy


def test_clear_manual_does_not_cancel_the_reaction_owner():
    controller = ExpressionController()
    controller.set_manual("sleepy", seconds=10)
    controller.advance(.3)
    token = controller.react("waiting")
    expected = face(controller.advance(.3))
    controller.clear_manual()
    assert controller.active_token is token and controller.active_kind == "waiting"
    assert face(controller.advance(.3)) == pytest.approx(expected)
    assert controller.cancel(token)
    assert face(controller.advance(.3)) == pytest.approx(face(ExpressionController().frame))


@pytest.mark.parametrize("kind", ["success", "error"])
def test_outcomes_finish_and_cannot_resume_as_zombie_reactions(kind):
    controller = ExpressionController()
    token = controller.react(kind)
    early = controller.advance(.3)
    assert controller.busy and controller.active_token is token
    assert any(abs(value) > 1e-6 for value in (early.head_bob, early.head_yaw, early.head_tilt))
    assert early.gesture_weight > 0
    settled = controller.advance(3)
    assert controller.active_kind is None and controller.active_token is None
    assert not controller.busy and not controller.cancel(token)
    assert_no_transient(settled)
    assert face(settled) == pytest.approx(face(ExpressionController().frame))
    assert_no_transient(controller.advance(10))


def test_outcomes_are_distinct_and_waiting_is_owner_controlled():
    frames = {}
    for kind in ("success", "error", "waiting"):
        controller = ExpressionController()
        token = controller.react(kind)
        frames[kind] = controller.advance(.3)
        if kind == "waiting":
            assert not controller.busy
            later = controller.advance(30)
            assert controller.active_token is token and controller.active_kind == kind
            assert face(later) == pytest.approx(face(frames[kind]))
            assert later.gesture_angles == frames[kind].gesture_angles
            assert later.gesture_hands == frames[kind].gesture_hands
            assert controller.cancel(token)
            assert_no_transient(controller.advance(.3))
    assert len({face(frame) for frame in frames.values()}) == 3


def test_replacement_rejects_stale_tokens_and_tokens_from_another_owner():
    controller = ExpressionController()
    stale = controller.react("success")
    current = controller.react("waiting")
    other = ExpressionController().react("waiting")
    assert not controller.cancel(stale)
    assert not controller.cancel(other)
    assert not controller.cancel(object())
    assert controller.active_token is current
    assert controller.cancel(current)
    assert not controller.cancel(current)
    controller.advance(.3)
    assert controller.active_kind is None and not controller.busy


def test_collision_priority_suppresses_motion_while_ownership_clocks_expire():
    controller = ExpressionController()
    controller.set_manual("happy", seconds=.5)
    token = controller.react("success")
    controller.advance(.3)
    priority = controller.advance(.3, base_emotion="surprised", priority=True)
    reference = ExpressionController().advance(.3, base_emotion="surprised", priority=True)
    assert face(priority) == pytest.approx(face(reference))
    assert_no_transient(priority)
    controller.advance(3, base_emotion="surprised", priority=True)
    assert controller.active_token is None and not controller.cancel(token)
    resumed = controller.advance(.3)
    assert face(resumed) == pytest.approx(face(ExpressionController().frame))
    assert_no_transient(resumed)
    assert not controller.busy


def test_reset_clears_transient_offsets_and_manual_override_immediately():
    controller = ExpressionController()
    controller.set_manual("sleepy", seconds=10)
    token = controller.react("error")
    controller.advance(.3)
    controller.reset()
    assert controller.active_token is None and controller.active_kind is None
    assert not controller.busy and not controller.cancel(token)
    assert_no_transient(controller.frame)
    assert face(controller.frame) == pytest.approx(face(ExpressionController().frame))
    assert controller.advance(0).blink == 0


def test_blink_has_closing_hold_reopening_and_deterministic_period():
    controller = ExpressionController()
    assert controller.advance(4.4).blink == pytest.approx(0)
    assert 0 < controller.advance(.04).blink < 1
    assert controller.advance(.05).blink == pytest.approx(1)
    assert controller.advance(.02).blink == pytest.approx(1)
    assert 0 < controller.advance(.08).blink < 1
    assert controller.advance(.08).blink == pytest.approx(0)
    assert not controller.busy
    single = ExpressionController().advance(4.44).blink
    stepped = ExpressionController()
    for _ in range(444):
        stepped.advance(.01)
    assert stepped.frame.blink == pytest.approx(single, abs=1e-9)
    assert stepped.advance(4.8).blink == pytest.approx(single, abs=1e-9)


def paint(robot):
    image = QImage(320, 300, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    try:
        painter.translate(160, 150)
        robot.paint(painter, None)
    finally:
        painter.end()
    return image


def test_repeated_paint_uses_frame_blink_without_advancing_any_state(qapp):
    controller = ExpressionController()
    robot = BrandRobot()
    token = controller.react("waiting")
    controller.advance(4.49)
    robot.expression = replace(controller.frame, blink=0)
    open_image = paint(robot)
    robot.expression = controller.frame
    assert robot.expression.blink == 1
    before = controller.frame
    before_angles, before_hands = dict(before.gesture_angles), dict(before.gesture_hands)
    closed_image = paint(robot)
    assert closed_image != open_image
    for _ in range(4):
        assert paint(robot) == closed_image
        assert controller.frame == before and robot.expression == before
        assert robot.expression.gesture_angles == before_angles
        assert robot.expression.gesture_hands == before_hands
        assert controller.active_token is token
        assert robot.time == 0


def test_audio_jaw_height_is_exact_through_face_blends_and_blink(qapp):
    controller = ExpressionController()
    robot = BrandRobot()
    for emotion in ("happy", "surprised", "sleepy"):
        controller.set_manual(emotion, seconds=10)
        for dt in (.04, .09, .2):
            robot.expression = controller.advance(dt)
            for opening in (0, .47, 1):
                robot.mouth = MouthPose(opening=opening, width=.8)
                width, height = robot.mouth_geometry()
                assert height == pytest.approx(1.8+13*opening)
                assert width == pytest.approx((20+3*robot.expression.smile)*.8)
    robot.expression = controller.advance(4.49-.99)
    assert robot.expression.blink == pytest.approx(1)
    assert robot.mouth_geometry()[1] == pytest.approx(14.8)


@pytest.fixture
def expression_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    source = QLineEdit("live target", window)
    source.setGeometry(650, 130, 160, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    actor.place(QPointF(350, 500))
    actor.advance_frame(0)
    yield window, actor, source
    actor.stop()


def test_turning_during_waiting_keeps_the_gesture_on_one_physical_hand(expression_surface):
    _, actor, _ = expression_surface
    actor.set_facing("left")
    advance(actor, 1.5)
    original_side = actor.robot.near_side
    token = actor.react("waiting")
    advance(actor, .3)
    hands = dict(actor.robot.hands)
    angles = {key: actor.robot.angles[key] for key in ("la", "lf", "ra", "rf")}
    actor.set_facing("right")
    for _ in range(90):
        actor.advance_frame(1/60)
        assert actor.robot.hands == hands
        assert {key: actor.robot.angles[key] for key in angles} == pytest.approx(angles)
    assert actor.robot.near_side != original_side
    assert actor.cancel_reaction(token)
    advance(actor, .3)
    actor.react("waiting")
    advance(actor, .3)
    assert actor.robot.hands == {"l": hands["r"], "r": hands["l"]}


@pytest.mark.parametrize("interrupt", ["stop", "power", "hide", "target_deleted", "held_target_deleted"])
def test_actor_lifecycle_clears_reaction_and_offsets_without_another_tick(expression_surface, interrupt):
    _, actor, source = expression_surface
    if interrupt == "target_deleted":
        actor.point_at(source)
        advance(actor, .4)
    elif interrupt == "held_target_deleted":
        assert actor.present_widget(source, hold=1.5, scale=2.5)
        advance(actor, 2.15)
        assert actor.presentation.state == "hold"
    actor.emotion("sleepy", seconds=10)
    token = actor.react("error")
    actor.advance_frame(.3)
    assert actor.expression.active_token is token
    if interrupt == "stop":
        actor.stop()
    elif interrupt == "power":
        actor.set_power(False)
    elif interrupt == "hide":
        actor.hide()
    else:
        delete(source)
    assert actor.expression.active_token is None
    assert not actor.cancel_reaction(token)
    assert_no_transient(actor.expression.frame)
    assert_no_transient(actor.robot.expression)
    assert face(actor.robot.expression) == pytest.approx(face(ExpressionController().frame))


def test_actor_reaction_cannot_override_a_command_or_exact_pointing(expression_surface):
    _, actor, _ = expression_surface
    actor.wave(seconds=2)
    actor.react("success")
    advance(actor, .3)
    assert actor.robot.hands[actor.robot.near_side] == "wave"
    assert actor.robot.expression.gesture_weight == 0
    point = actor.robot.mapToScene(QPointF(95, -40))
    actor.point_at(lambda: point)
    actor.react("error")
    advance(actor, .6)
    assert actor.robot.hands["r"] == "point"
    assert actor.robot.body_yaw == 0
    delta = actor.robot.finger_tip("r")-point
    assert math.hypot(delta.x(), delta.y()) < .05
    assert actor.robot.expression.gesture_weight == 0


def test_reaction_preserves_held_item_contacts_and_hand_ownership(expression_surface):
    _, actor, source = expression_surface
    assert actor.present_widget(source, hold=1.5, scale=2.5)
    advance(actor, 2.15)
    assert actor.presentation.state == "hold"
    token = actor.react("success")
    advance(actor, .3)
    item = actor.presentation.item
    assert actor.expression.active_token is token
    assert actor.presentation.state == "hold" and item is not None and actor.robot.holding
    assert actor.robot.hands == {"l": "grip", "r": "grip"}
    assert actor.robot.expression.gesture_weight == 0
    for side, x in (("l", item.rect.left()-6), ("r", item.rect.right()+6)):
        wrist = actor.robot.mapToScene(actor.robot.wrist(side))
        contact = actor.robot.mapToScene(QPointF(x, item.rect.center().y()))
        delta = wrist-contact
        assert math.hypot(delta.x(), delta.y()) < .05


def test_actor_reactions_keep_actual_player_jaw_on_pause_seek_and_rate(expression_surface, qtbot, tmp_path):
    window, actor, _ = expression_surface
    path = write_wav(tmp_path / "expression_voice.wav", voice_sample())
    output = QAudioOutput(window)
    output.setMuted(True)
    player = QMediaPlayer(window)
    player.setAudioOutput(output)
    actor.bind_audio(player, [path])
    actor.emotion("happy", seconds=10)
    token = actor.react("waiting")

    def assert_current_jaw():
        before = actor.lip_sync.sample()
        actor.advance_frame(.1)
        after = actor.lip_sync.sample()
        assert actor.robot.mouth.opening == pytest.approx(before.opening, abs=.03)
        assert actor.robot.mouth.opening == pytest.approx(after.opening, abs=.03)
        assert actor.robot.mouth_geometry()[1] == pytest.approx(1.8+13*actor.robot.mouth.opening)
        assert actor.expression.active_token is token

    try:
        player.setSource(QUrl.fromLocalFile(str(path)))
        player.play()
        qtbot.waitUntil(lambda: player.position() >= 450, timeout=5000)
        assert_current_jaw()
        assert actor.robot.mouth.opening > .1
        player.pause()
        assert_current_jaw()
        assert actor.robot.mouth == MouthPose()
        assert actor.robot.mouth_geometry()[1] == pytest.approx(1.8)
        player.setPosition(1000)
        player.play()
        qtbot.waitUntil(lambda: player.playbackState() == QMediaPlayer.PlayingState)
        assert_current_jaw()
        assert actor.robot.mouth.opening == 0
        player.setPosition(1550)
        qtbot.waitUntil(lambda: actor.lip_sync.sample().opening > .8, timeout=3000)
        player.setPlaybackRate(1.5)
        qtbot.waitUntil(lambda: player.position() >= 1700, timeout=3000)
        assert_current_jaw()
        assert actor.robot.mouth.opening > .8
    finally:
        player.stop()
        actor.lip_sync.close()
