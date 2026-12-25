"""Concurrent showcase cues on real Qt widgets, without wall-clock waits."""
from __future__ import annotations

import json
from types import SimpleNamespace
import wave

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QPushButton, QWidget

from application_test_lab.guided_tour.clock import ActiveClock
from screph_character.demos.showcase_director import CharacterDirector
from screph_character.presentation.host import PresentationHost


@pytest.fixture
def stage(qtbot, tmp_path):
    now = [0.0]
    clock = ActiveClock(lambda: now[0])
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    button = QPushButton("Actual scene control", host)
    button.setObjectName("sceneControl")
    button.setGeometry(390, 230, 220, 70)
    host.show()
    qtbot.waitExposed(host)
    director = CharacterDirector(SimpleNamespace(clock=clock, output=tmp_path))
    director.scene = "coins"
    assert director.set_host(host)

    def advance(seconds, *, step=.05):
        remaining = seconds
        while remaining > 1e-9:
            delta = min(step, remaining)
            now[0] += delta
            director.advance()
            remaining -= delta

    advance(1.3)
    yield director, host, button, clock, now, advance
    director.close()


@pytest.mark.parametrize("owner", ["score", "element"])
def test_finite_external_owner_uses_active_time_while_physics_step_stays_bounded(stage, owner):
    from screph_character.presentation.zoom import ElementZoom
    director, host, button, _, now, _ = stage
    director._frame_seconds_limit = .1
    actor = director.actor
    baseline = actor.robot.time
    if owner == "score":
        assert actor.play_editor_action("coffee", seconds=1.3)
    else:
        zoom = ElementZoom(host, actor)
        assert zoom.start(button, seconds=.25, hold_seconds=.6)
    now[0] += .8
    director.advance()
    assert actor.robot.time == pytest.approx(baseline + .1)
    if owner == "score":
        assert actor.editor_action._elapsed == pytest.approx(.8)
        now[0] += .5
    else:
        assert zoom.state == "lift"
        now[0] += 1.3
    director.advance()
    assert not actor.presentation.busy
    if owner == "score":
        assert actor.editor_action.records[-1]["actual_seconds"] == pytest.approx(1.3)
    else:
        zoom.close()


def test_presentation_carries_real_snapshot_through_depth_and_leaves_control_usable(stage, qtbot):
    director, _, button, _, _, advance = stage
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    original = button.geometry()
    receipt = director.cue("present", target=button, scale=3.2, hold=.6)
    assert receipt["accepted"] and not receipt["completed"]
    advance(2.1)
    actor = director.actor
    assert actor.presentation.state == "hold"
    assert actor.robot.holding and actor.presentation.item.isVisible()
    assert actor.presentation.item.pixmap.width() > button.width()
    assert receipt["max_zoom"] > 2.5
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicked == [True]
    assert button.geometry() == original
    advance(2.6)
    assert receipt["completed"] and not receipt["interrupted"]
    assert actor.presentation.item is None and not actor.robot.holding
    assert actor.robot.scale() == actor.character_scale
    phases = [item["phase"] for item in receipt["phases"]]
    for phase in ("approach", "grip", "forward", "hold", "back", "release", "return", "completed"):
        assert phase in phases
    hold = next(item for item in receipt["phases"] if item["phase"] == "hold")
    assert hold["snapshot_visible"] and hold["holding"]
    assert receipt["target"]["object_name"] == "sceneControl"
    assert receipt["scene"] == "coins"
    json.dumps(director.report())


def test_pause_freezes_pose_gesture_and_crt_without_later_jump(stage):
    director, _, _, clock, now, advance = stage
    receipt = director.cue("depth", scale=3.2, hold=.8)
    advance(1.6)
    actor = director.actor
    before = (actor.robot.pos(), actor.robot.scale(), actor.robot.time,
              actor.presentation.session.elapsed, director.report())
    clock.pause()
    now[0] += 30.0
    director.advance()
    assert (actor.robot.pos(), actor.robot.scale(), actor.robot.time,
            actor.presentation.session.elapsed, director.report()) == before
    clock.resume()
    advance(.05)
    assert actor.presentation.session.elapsed == pytest.approx(before[3]+.05)
    assert not receipt["completed"]
    off = director.cue("power_off")
    advance(.3)
    frame = actor.robot.power_frame
    clock.pause()
    now[0] += 30
    director.advance()
    assert actor.robot.power_frame == frame and not off["completed"]
    clock.resume()
    advance(.7)
    assert off["completed"] and actor.power.state == "off"
    on = director.cue("power_on")
    advance(1.2)
    assert on["completed"]


def test_point_replaces_presentation_without_wait_or_snapshot_and_uses_region(stage):
    director, _, button, _, _, advance = stage
    carried = director.cue("present", button)
    advance(1.8)
    actor = director.actor
    pointed = director.cue("point", button, region=lambda: QRectF(0, 0, 40, 30))
    assert carried["interrupted"] and carried["reason"] == "superseded"
    assert pointed["accepted"]
    assert actor.presentation.item is None and not actor.presentation.busy
    assert actor.robot.scale() == actor.character_scale
    advance(.7)
    assert pointed["completed"]
    assert actor.target_snapshot.rect.width() == pytest.approx(40)


@pytest.mark.parametrize("kind", ["wave", "thumbs_up", "peace", "celebrate", "emotion", "reaction"])
def test_finite_gesture_and_expression_completion_uses_active_frames(stage, kind):
    director, _, _, _, _, advance = stage
    receipt = director.cue(kind, seconds=.3)
    assert receipt["accepted"] and not receipt["completed"]
    advance(.15)
    assert not receipt["completed"]
    advance(2.0 if kind == "reaction" else .3)
    assert receipt["completed"] and not receipt["interrupted"]


def test_relocation_reports_actual_method_rejection_and_no_late_destination(stage):
    director, _, button, _, _, advance = stage
    actor = director.actor
    start = QPointF(actor.robot.pos())
    goal = QPointF(820, start.y())
    boost = director.cue("boost", destination=goal, seconds=.5)
    assert boost["accepted"] and boost["method"] == "boost"
    advance(.25)
    assert actor.robot.boost_level > 0
    cruise = next(phase for phase in boost["phases"] if phase["phase"] == "boost_cruise")
    assert cruise["boost_level"] > 0 and boost["max_abs_lean"] >= 80
    wave_receipt = director.cue("wave", seconds=.2)
    assert boost["interrupted"] and not actor.relocation.active
    interrupted_at = QPointF(actor.robot.pos())
    advance(.7)
    assert wave_receipt["completed"] and actor.robot.pos() == interrupted_at
    teleport = director.cue("teleport", destination=QPointF(800, 140), seconds=.5)
    assert teleport["accepted"] and teleport["method"] == "teleport"
    advance(.5)
    assert teleport["completed"]
    assert {phase["phase"] for phase in teleport["phases"]} >= {"disappearing", "appearing", "reached"}
    obstructed = QPointF(button.geometry().center())
    rejected = director.cue("boost", destination=obstructed)
    assert not rejected["accepted"] and not rejected["completed"]
    assert rejected["phase"] == "rejected"


def test_default_boost_chooses_clear_horizontal_corridor_and_records_flame(stage):
    director, _, _, _, _, advance = stage
    start = QPointF(director.actor.robot.pos())
    receipt = director.cue("boost")
    assert receipt["accepted"] and receipt["method"] == "boost"
    assert receipt["destination"][1] == pytest.approx(start.y())
    assert abs(receipt["destination"][0]-start.x()) >= 200
    advance(.25)
    assert receipt["max_boost_level"] > 0 and receipt["max_abs_lean"] >= 80
    assert any(phase["phase"] == "boost_cruise" for phase in receipt["phases"])
    advance(.3)
    assert receipt["completed"] and not receipt["interrupted"]


def test_host_switch_and_scene_clear_revoke_ownership_and_keep_timer_stopped(stage, qtbot):
    director, _, button, _, _, advance = stage
    old = director.actor
    timer = old.timer
    receipt = director.cue("present", button)
    advance(2.1)
    director.clear_scene()
    assert receipt["interrupted"] and receipt["reason"] == "scene_changed"
    assert old.timer is timer and not timer.isActive()
    assert old.power.powered and old.presentation.item is None
    relocation = director.cue("teleport", destination=QPointF(820, 140))
    advance(.1)
    replacement = QWidget()
    replacement.resize(1000, 700)
    qtbot.addWidget(replacement)
    replacement.show()
    qtbot.waitExposed(replacement)
    assert director.set_host(replacement)
    assert relocation["interrupted"] and relocation["reason"] == "host_switch"
    assert not old.timer.isActive() and not old.isVisible()
    assert not old.relocation.active and old.world._app is None
    assert director.actor is not old and not director.actor.timer.isActive()
    advance(1.3)
    assert director.actor.power.powered
    director.close()
    director.close()
    assert director.actor is None
    assert not director.cue("wave")["accepted"]


def test_scene_change_and_returning_from_dialog_keep_last_working_position(stage, qtbot):
    director, host, _, _, _, advance = stage
    destination = QPointF(810, 490)
    receipt = director.cue("teleport", destination=destination)
    advance(.5)
    assert receipt["completed"]
    retained = QPointF(director.actor.robot.pos())
    for _ in range(3):
        director.clear_scene()
        advance(.1)
        assert director.actor.robot.pos() == retained

    dialog = QWidget()
    dialog.resize(600, 400)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert director.set_host(dialog)
    advance(1.3)
    assert director.set_host(host)
    advance(1.3)
    assert director.actor.robot.pos() == retained


def test_automatic_travel_balance_survives_host_replacement(stage, qtbot):
    director, host, _, _, _, advance = stage
    dialog = QWidget()
    dialog.resize(1000, 700)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    methods = []
    for index in range(5):
        if index in {2, 3}:
            assert director.set_host(dialog if index == 2 else host)
            advance(1.3)
        x = 810 if director.actor.motion.position.x < 500 else 180
        receipt = director.cue("travel", destination=QPointF(x, 500))
        assert receipt["accepted"]
        advance(.5)
        assert receipt["completed"]
        methods.append(receipt["method"])
    assert methods == ["boost"] * 4 + ["teleport"]


def test_invalid_widget_and_unprepared_push_reject_without_changing_control(stage):
    director, _, button, _, _, _ = stage
    before = button.geometry()
    for kind in ("present", "push", "point", "observe"):
        receipt = director.cue(kind)
        assert not receipt["accepted"] and receipt["reason"] == "target_unavailable"
    push = director.cue("push", button)
    assert not push["accepted"]
    assert button.geometry() == before and button.isEnabled()


def test_prepared_push_restores_control_on_cancel(stage, qtbot):
    director, host, _, _, _, advance = stage
    control = QPushButton("Prepared control")
    prepared = PresentationHost(control, host)
    prepared.setGeometry(650, 250, 240, 100)
    prepared.show()
    control.show()
    original = control.geometry()
    receipt = director.cue("push", control)
    assert receipt["accepted"]
    advance(.9)
    assert prepared.busy
    assert receipt["max_push_offset"] > 0
    assert any(phase["phase"] == "push_displaced" and phase["push_offset"] > 0
               for phase in receipt["phases"])
    director.clear_scene()
    assert receipt["interrupted"]
    assert receipt["push_restored"] and receipt["push_offset"] == 0
    assert not prepared.busy and control.geometry() == original
    completed = director.cue("push", control)
    advance(2.6)
    assert completed["completed"] and completed["max_push_offset"] > 0, {
        key: completed.get(key) for key in ("accepted", "phase", "reason", "max_push_offset", "push_restored")}
    assert completed["push_restored"] and completed["push_offset"] == 0
    with qtbot.waitSignal(control.clicked):
        qtbot.mouseClick(control, Qt.MouseButton.LeftButton)
    prepared.close()


def test_audio_binds_once_per_actor_and_screenshot_is_owned_host(stage, tmp_path, qtbot):
    director, _, button, _, _, advance = stage
    path = tmp_path / "narration.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 800)
    player = QMediaPlayer(director)
    assert director.bind_audio(player, [path])
    binding = director.actor.lip_sync
    assert not director.bind_audio(player, [path])
    assert director.actor.lip_sync is binding
    folder = tmp_path / "character"
    folder.mkdir()
    receipt = director.cue("present", button, hold=.6)
    advance(2.1)
    hold = next(item for item in receipt["phases"] if item["phase"] == "hold")
    captured = QImage(hold["screenshot"])
    assert not captured.isNull()
    assert captured.size() == director.host.grab().size()
    director.close()
    assert binding.player is None
