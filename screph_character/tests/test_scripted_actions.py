"""Expressive scores keep timing, contacts, frame ownership and cleanup honest."""
import math
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QPointF

from screph_character.action_catalog import ACTION_CATALOG, TARGET_ACTIONS
from screph_character.demos.scene_actions import SceneActions
from screph_character.presentation.recovery import PoseSample
from screph_character.scripted_motion import settle
from screph_character.tests.test_editor_actions import action_actor


@pytest.mark.parametrize("definition", ACTION_CATALOG, ids=lambda action: action.name)
def test_all_scores_are_finite_restore_rig_and_retire_props(action_actor, definition):
    _, actor, target = action_actor
    home = PoseSample.capture(actor)
    actor.play_editor_action(definition.name, target=target if definition.target else None)
    assert actor.editor_action_busy and actor.presentation.external is actor.editor_action
    for _ in range(30):
        actor.advance_frame(definition.seconds/30)
        pose = PoseSample.capture(actor)
        assert all(math.isfinite(value) for value in pose.values.values())
        assert actor.robot.x() == home.values["x"]
    assert not actor.editor_action_busy and not actor.presentation.busy
    final = PoseSample.capture(actor)
    assert final.values == pytest.approx(home.values)
    assert final.hands == home.hands and not actor.robot.action_props
    receipt = actor.editor_action.records[-1]
    assert receipt["reason"] == "completed" and receipt["duration_matches"]


def test_new_score_has_no_pose_snap_and_eased_motion_settles(action_actor):
    _, actor, _ = action_actor
    home = PoseSample.capture(actor)
    assert actor.play_editor_action("salute", seconds=2.)
    assert PoseSample.capture(actor).values == pytest.approx(home.values)
    actor.advance_frame(.001)
    assert PoseSample.capture(actor).values == pytest.approx(home.values, abs=.001)
    # A spring response has acceleration, overshoot and zero endpoint velocity.
    assert settle(0) == 0 and settle(1) == pytest.approx(1)
    assert max(settle(i/100) for i in range(101)) > 1.05
    assert abs((settle(1)-settle(.999999))/.000001) < .001
    assert abs((settle(.000001)-settle(0))/.000001) < .001


def test_both_hands_point_at_one_live_target_and_target_loss_releases_owner(action_actor):
    _, actor, target = action_actor
    assert actor.play_editor_action("point_both", target=target, seconds=2.)
    actor.advance_frame(1.)
    snapshot = actor.target_snapshot
    assert snapshot.available
    assert actor.robot.look.x() > 0 and actor.robot.head_yaw > 0
    for side in ("l", "r"):
        shoulder = actor.robot.mapToScene(actor.robot._arm_points(side)[0])
        actual = actor.robot.finger_tip(side)-shoulder
        desired = snapshot.point-shoulder
        cosine = (actual.x()*desired.x()+actual.y()*desired.y()) / (math.hypot(actual.x(),actual.y())*math.hypot(desired.x(),desired.y()))
        assert cosine > .98 and actor.robot.hands[side] == "point"
    target.hide()
    assert not actor.editor_action_busy and actor.presentation.external is None
    assert actor.editor_action.records[-1]["reason"] == "target-unavailable"
    with pytest.raises(ValueError):
        actor.play_editor_action("measure")


@pytest.mark.parametrize("name,kind", [("nervous_smoke","cigarette"), ("coffee","mug"), ("search","magnifier"), ("wait","watch")])
def test_props_are_attached_to_pose_and_cannot_survive_cancel(action_actor, name, kind):
    _, actor, _ = action_actor
    assert actor.play_editor_action(name, seconds=3.)
    actor.advance_frame(1.)
    assert kind in {prop.kind for prop in actor.robot.action_props}
    assert actor.robot.boundingRect().top() <= -200
    actor.cancel_editor_action()
    assert not actor.robot.action_props
    actor.advance_frame(.1)
    assert not actor.robot.action_props


def test_reduced_motion_keeps_semantics_without_body_hops(action_actor):
    _, actor, _ = action_actor
    home = QPointF(actor.robot.pos())
    assert actor.play_editor_action("dance", seconds=2., reduced_motion=True)
    actor.advance_frame(.5)
    assert actor.robot.pos() == home
    assert actor.robot.transform().isIdentity()
    assert "peace" in actor.robot.hands.values()


def test_scene_accent_never_cancels_a_later_manual_owner(action_actor):
    _, actor, _ = action_actor
    companion = NS(director=NS(actor=actor,active=None), _scope=None, _elapsed=1., execution=NS(parameters={}))
    actions = SceneActions(companion)
    actions.queue("step", "before", "coffee")
    actions.advance()
    assert actions.active and actor.editor_action_busy
    actor.play_editor_action("facepalm")
    actions.cancel("semantic_action")
    assert actor.editor_action_busy and actor.editor_action._name == "facepalm"
    assert actions.records[-1]["status"] == "interrupted"


def test_waiting_accent_uses_computation_idle_time_and_yields_to_input(action_actor):
    from screph_character.incidental_attention import IncidentalAttention
    _, actor, _ = action_actor
    attention = IncidentalAttention()
    companion = NS(director=NS(actor=actor, active=None, cursor_attention=NS(policy=attention)),
                   _scope=object(), _elapsed=1., execution=NS(parameters={}))
    actions = SceneActions(companion)
    actions.queue("computation", "wait", "coffee")
    attention.offer("drag", "input", now=1., duration=1.)
    actions.advance()
    assert actions.pending and not actor.editor_action_busy
    companion._elapsed = 2.4
    attention.advance(companion._elapsed)
    actions.advance()
    assert actions.owns(actor)
    actions.cancel("semantic_action")
    assert not actor.editor_action_busy and actions.records[-1]["status"] == "interrupted"


def test_gaze_advances_on_same_frame_while_hands_perform(action_actor):
    _, actor, _ = action_actor
    actor.look_at(lambda: actor.robot.pos()+QPointF(-200,-100), identity="click")
    assert actor.play_editor_action("coffee", seconds=2.)
    actor.advance_frame(.12)
    assert actor.robot.look.x() < 0 and actor.robot.head_yaw < 0
    assert actor.presentation.external is actor.editor_action


def test_interruption_retains_visible_pose_then_recovers_on_existing_clock(action_actor):
    _, actor, _ = action_actor
    actor.play_editor_action("coffee", seconds=2.)
    actor.advance_frame(.8)
    visible = PoseSample.capture(actor)
    actor.cancel_editor_action()
    assert not actor.editor_action_busy and not actor.robot.action_props
    assert PoseSample.capture(actor).values == pytest.approx(visible.values)
    assert actor.presentation.recovery is not None
    actor.advance_frame(.31)
    assert not actor.presentation.busy
    receipt = actor.editor_action.records[-1]
    assert receipt["reason"] == "cancelled" and not receipt["duration_matches"]


def test_replacement_begins_at_visible_pose_instead_of_neutral(action_actor):
    _, actor, _ = action_actor
    actor.play_editor_action("coffee", seconds=2.)
    actor.advance_frame(.8)
    visible = PoseSample.capture(actor)
    actor.play_editor_action("bow", seconds=2.)
    assert PoseSample.capture(actor).values == pytest.approx(visible.values)
    assert PoseSample.capture(actor).hands == visible.hands


def test_auto_accent_freezes_with_the_demonstration_pause(qtbot, monkeypatch):
    import screph_character.demos.companion as companion_module
    from PySide6.QtWidgets import QWidget
    from screph_character.tests.test_demonstration_integration import WaitingDemo

    wall = [0.]
    monkeypatch.setattr(companion_module, "monotonic", lambda: wall[0])
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    host.show()
    execution = WaitingDemo(host, parameters={})
    companion = companion_module.attach_character(execution)
    companion.timer.stop()
    execution.start()
    for _ in range(30):
        wall[0] += .1
        companion._tick()
    actor = companion.director.actor
    companion.scene_actions.queue("paused_scene", "before", "coffee")
    companion.scene_actions.advance()
    assert companion.scene_actions.owns(actor)
    wall[0] += .1
    companion._tick()
    execution.clock.pause()
    execution.demo_editor = NS(replay_paused=False, waiting_for_character=False)
    frozen, elapsed = PoseSample.capture(actor), actor.editor_action._elapsed
    for _ in range(10):
        wall[0] += .5
        companion._tick()
    assert PoseSample.capture(actor).values == frozen.values
    assert actor.editor_action._elapsed == elapsed
    execution.clock.resume()
    wall[0] += .1
    companion._tick()
    assert actor.editor_action._elapsed == pytest.approx(elapsed+.1)
    execution._finish()


def test_accent_cleanup_after_native_actor_deletion(action_actor):
    from shiboken6 import delete
    _, actor, _ = action_actor
    companion = NS(director=NS(actor=actor, active=None), _scope=None, _elapsed=1., execution=NS(parameters={}))
    actions = SceneActions(companion)
    actions.queue("step", "before", "coffee")
    actions.advance()
    assert actions.owns(actor)
    delete(actor)
    actions.advance()
    actions.cancel("closed")
    assert actions.active is None and not actions.owns(actor)
    assert actions.records[-1]["reason"] == "owner_unavailable"


def test_curated_beats_reference_current_scenes_and_finite_actions():
    from application_test_lab.demo_character_cues import SCENE_CUES
    from application_test_lab.demo_script_catalog import scene_cards
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from screph_character.action_catalog import EDITOR_ACTIONS

    assert set(SCENE_CUES) == {definition.scenario_id for definition in DEMONSTRATIONS}
    for scenario, beats in SCENE_CUES.items():
        keys = {card.key for card in scene_cards(scenario)}
        assert all(key in keys and boundary in {"before", "after", "wait"}
                   and action in EDITOR_ACTIONS for key, boundary, action in beats), scenario
