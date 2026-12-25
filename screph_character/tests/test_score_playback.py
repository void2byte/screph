"""Authored beats share scene time and never own the scenario scheduler."""
from types import SimpleNamespace as NS

import pytest

from application_test_lab.guided_tour.clock import ActiveClock
from screph_character.score_playback import ScorePlayback
from screph_character.speech_score import combine_scores, parse_score, ScoreSyntaxError


class Actor:
    def __init__(self):
        self.editor_action = NS(run_id=0, busy=False, records=[], _elapsed=0.)
        self.power = NS(powered=True, busy=False)
        self.busy = self.editor_position_owned = False
        self.calls = []
        self.cancelled = 0

    def isVisible(self):
        return True

    def play_editor_action(self, action, *, seconds, reduced_motion):
        self.editor_action.run_id += 1
        self.editor_action.busy = True
        self.editor_action._elapsed = 0.
        self.calls.append((action, seconds, reduced_motion))
        return True

    def cancel_editor_action(self):
        self.cancelled += 1
        self.finish("cancelled")

    def finish(self, reason="completed"):
        self.editor_action.busy = False
        self.editor_action.records.append(dict(reason=reason, actual_seconds=self.editor_action._elapsed))


@pytest.fixture
def playback():
    now = [50.]
    clock = ActiveClock(lambda: now[0])
    actor = Actor()
    director = NS(actor=actor, active=None, execution=NS(clock=clock, parameters={}), _live=lambda: True)
    score = director.score = ScorePlayback(director)
    return score, director, actor, clock, now


def begin(score, clock, text):
    return score.begin("scene", parse_score(text).cues, clock=clock.elapsed, started=clock.elapsed())


def test_two_beats_use_absolute_scene_offsets_and_preserve_authored_gaps(playback):
    score, _, actor, clock, now = playback
    begin(score, clock, "[[skrep 00:01.200 nod 1.5s]][[skrep 00:04.000 coffee 2s]]")
    now[0] += 1.199
    score.advance()
    assert actor.calls == []
    now[0] = 51.2
    score.advance()
    assert actor.calls == [("nod", pytest.approx(1.5), False)]
    actor.editor_action._elapsed = 1.5
    actor.finish()
    now[0] = 52.7
    score.advance()
    assert score.records[0]["status"] == "completed"
    assert len(actor.calls) == 1 and score.has_scene("scene")
    now[0] = 54.
    score.advance()
    assert actor.calls[-1] == ("coffee", pytest.approx(2.), False)
    assert score.records[1]["started_seconds"] == pytest.approx(4.)


def test_active_clock_pause_does_not_start_or_expire_a_beat(playback):
    score, _, actor, clock, now = playback
    begin(score, clock, "[[skrep 00:01.000 nod 1s]]")
    now[0] += 1.
    clock.pause()
    now[0] += 60.
    score.advance()
    assert actor.calls == [] and score.records[0]["status"] == "pending"
    clock.resume()
    score.advance()
    assert actor.calls == [("nod", pytest.approx(1.), False)]


@pytest.mark.parametrize("blocker", ["presentation", "editor", "position", "power"])
def test_foreground_work_wins_and_missed_beat_never_runs_late(playback, blocker):
    score, director, actor, clock, now = playback
    begin(score, clock, "[[skrep 00:00.000 nod 1s]]")
    if blocker == "presentation":
        director.active = object()
    elif blocker == "editor":
        actor.busy = True
    elif blocker == "position":
        actor.editor_position_owned = True
    else:
        actor.power.busy = True
    score.advance()
    assert actor.calls == []
    now[0] += 1.1
    director.active = None
    actor.busy = actor.editor_position_owned = actor.power.busy = False
    score.advance()
    assert actor.calls == []
    assert score.records[0]["status"] == "skipped"
    assert score.records[0]["reason"] == "cue_deadline"


def test_late_available_beat_plays_only_until_authored_deadline(playback):
    score, director, actor, clock, now = playback
    director.active = object()
    begin(score, clock, "[[skrep 00:00.000 nod 2s]]")
    score.advance()
    now[0] += .8
    director.active = None
    score.advance()
    assert actor.calls == [("nod", pytest.approx(1.2), False)]
    assert score.records[0]["lateness_seconds"] == pytest.approx(.8)


def test_semantic_input_defers_new_marks_and_releases_running_pose(playback):
    from screph_character.incidental_attention import IncidentalAttention
    score, director, actor, clock, now = playback
    policy = IncidentalAttention()
    director.cursor_attention = NS(policy=policy)
    begin(score, clock, "[[skrep 00:00.000 nod 2s]]")
    policy.offer("click", "click", now=0., duration=.5)
    score.advance()
    assert not actor.calls
    now[0] += .9
    policy.advance(clock.elapsed())
    score.advance()
    assert actor.calls == [("nod", pytest.approx(1.1), False)]
    policy.offer("key", "key", now=clock.elapsed(), duration=1.)
    score.advance()
    assert actor.cancelled == 1
    assert score.records[0]["reason"] == "semantic_action"


def test_highlight_does_not_block_authored_mark(playback):
    from screph_character.incidental_attention import IncidentalAttention
    score, director, actor, clock, _ = playback
    policy = IncidentalAttention()
    director.cursor_attention = NS(policy=policy)
    policy.offer("highlight", "result", now=0., duration=3.)
    begin(score, clock, "[[skrep 00:00.000 nod 2s]]")
    score.advance()
    assert actor.calls == [("nod", pytest.approx(2.), False)]


@pytest.mark.parametrize("terminal", ["end", "close"])
def test_step_end_or_cancel_releases_only_score_pose_and_pending_beats(playback, terminal):
    score, _, actor, clock, _ = playback
    token = begin(score, clock, "[[skrep 00:00.000 nod 1s]][[skrep 00:02.000 coffee 2s]]")
    score.advance()
    actor.editor_action._elapsed = .4
    assert score.owns(actor)
    score.end(token) if terminal == "end" else score.close("cancelled")
    assert actor.cancelled == 1 and not actor.editor_action.busy
    assert not score.contexts and not score.owns(actor)
    assert [row["status"] for row in score.records] == ["interrupted", "skipped"]
    score.close()
    assert actor.cancelled == 1


def test_replaced_pose_is_not_cancelled_by_score_cleanup(playback):
    score, _, actor, clock, _ = playback
    token = begin(score, clock, "[[skrep 00:00.000 nod 1s]]")
    score.advance()
    actor.play_editor_action("coffee", seconds=3., reduced_motion=False)
    assert not score.owns(actor)
    score.end(token)
    assert actor.cancelled == 0 and actor.editor_action.busy
    assert score.records[0]["reason"] == "other_pose_owner"


def test_host_replacement_cannot_release_new_actors_pose(playback):
    score, director, old, clock, _ = playback
    begin(score, clock, "[[skrep 00:00.000 nod 1s]]")
    score.advance()
    replacement = director.actor = Actor()
    replacement.play_editor_action("coffee", seconds=2., reduced_motion=False)
    score.close("host_switch")
    assert old.cancelled == replacement.cancelled == 0
    assert replacement.editor_action.busy
    assert score.records[0]["reason"] == "owner_unavailable"


def test_scene_bridge_combines_all_speech_sources_on_one_timeline():
    from screph_character.demos.scripted_score import scene_cues
    values = dict(speech_text="[[skrep 00:00.000 nod 1s]]", result_speech="[[skrep 00:04.000 coffee 1s]]",
                  commands=[dict(kind="caption", speech_text="[[skrep 00:02.000 shrug 1s]]")])
    assert [cue.at_seconds for cue in scene_cues(values)] == [0., 2., 4.]
    values["result_speech"] = "[[skrep 00:00.500 coffee 1s]]"
    with pytest.raises(ScoreSyntaxError, match="overlap"):
        scene_cues(values)
    with pytest.raises(ScoreSyntaxError, match="8 cues"):
        combine_scores(*[f"[[skrep 00:{index:02}.000 nod 1s]]" for index in range(9)])


def test_scene_commands_score_adds_no_yield_and_close_releases_it(monkeypatch, playback):
    from application_test_lab import demo_authoring, narration
    from application_test_lab.demo_script_runtime import SceneCommands
    score, director, actor, clock, _ = playback
    ex = director.execution
    ex.character = director
    ex.cancel_requested = False
    values = dict(speech_text="[[skrep 00:00.000 nod 3s]]", result_text="", commands=[dict(kind="narration"), dict(kind="action")])
    monkeypatch.setattr(demo_authoring, "scene_edit", lambda *_: None)
    monkeypatch.setattr(demo_authoring, "rendered_scene", lambda *_, **__: values)
    def empty(*_, **__):
        yield from ()
    monkeypatch.setattr(narration, "finish_speaking", empty)
    monkeypatch.setattr(narration, "start_speaking", lambda *_: None)
    scene = SceneCommands(ex, "scene")
    assert list(scene.before_action()) == []
    score.advance()
    assert actor.editor_action.busy
    ex.cancel_requested = True
    scene.close()
    assert scene.evidence["status"] == "cancelled"
    assert not score.contexts and not actor.editor_action.busy


def test_authored_quiet_interval_suppresses_scene_and_speech_accents(playback):
    from application_test_lab.demo_character_cues import queue_scene_cue
    from screph_character.demos.speech_actions import SpeechActions
    from screph_character.demos.scripted_score import begin_scene_score
    score, director, _, clock, _ = playback
    calls, cancelled = [], []
    scene_actions = NS(queue=lambda *args, **kw: calls.append((args, kw)), cancel=cancelled.append,
                       cancel_speech=lambda reason: None)
    companion = NS(director=director, scene_actions=scene_actions, _elapsed=0.)
    ex = director.execution
    ex.scenario_id = "demo.agent-skills"
    ex.demonstration_character = companion
    companion.execution = ex
    director.scene = "runtime_probe"
    handle = begin_scene_score(ex, "runtime_probe", {"speech_text": "[[skrep 00:10.000 nod 1s]]"}, started=clock.elapsed())
    assert handle and cancelled == ["authored_score"]
    queue_scene_cue(ex, "runtime_probe", "wait")
    speech = SpeechActions(companion)
    speech.begin(text="Long instruction", duration_s=60.)
    speech.advance(40.)
    assert calls == []
    assert len(speech._beats) == 3


def test_real_director_new_beat_does_not_consume_time_before_its_onset(qtbot, tmp_path):
    from PySide6.QtWidgets import QWidget
    from screph_character.demos.showcase_director import CharacterDirector
    now = [0.]
    clock = ActiveClock(lambda: now[0])
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    director = CharacterDirector(NS(clock=clock, parameters={}, output=tmp_path), capture_phases=False)
    try:
        assert director.set_host(host)
        for _ in range(30):
            now[0] += .05
            director.advance()
        actor = director.actor
        assert actor.power.powered and not actor.power.busy
        token = begin(director.score, clock, "[[skrep 00:01.000 coffee 1s]]")
        now[0] += 1.
        director.advance()
        assert actor.editor_action.busy
        assert actor.editor_action._elapsed == pytest.approx(0.)
        clock.pause()
        now[0] += 30.
        director.advance()
        assert actor.editor_action._elapsed == pytest.approx(0.)
        from time import monotonic
        from screph_character.demos.companion import DemonstrationCharacter
        def unexpected_failure():
            raise AssertionError("Paused companion tick failed")
        companion = NS(_closed=False, execution=director.execution, director=director,
                       _last_wall=monotonic()-1., _paused=lambda: True,
                       scene_actions=NS(owns=lambda actor: False), _fail=unexpected_failure)
        DemonstrationCharacter._tick(companion)
        assert actor.editor_action._elapsed == pytest.approx(0.)
        clock.resume()
        now[0] += .4
        director.advance()
        assert actor.editor_action._elapsed == pytest.approx(.4)
        director.score.end(token)
        assert not actor.editor_action.busy and actor.presentation.external is None
        assert not actor.timer.isActive()
    finally:
        director.close()


def test_deleted_qt_host_releases_score_without_touching_deleted_children(qtbot):
    from PySide6.QtWidgets import QWidget
    from shiboken6 import delete, isValid
    from screph_character.demos.showcase_director import CharacterDirector
    now = [0.]
    clock = ActiveClock(lambda: now[0])
    host = QWidget()
    host.resize(1000, 700)
    # This test deliberately deletes the C++ owner; manage its lifetime here
    # so pytest-qt does not call close() on the deleted wrapper at teardown.
    host.show()
    qtbot.waitExposed(host)
    director = CharacterDirector(NS(clock=clock, parameters={}), capture_phases=False)
    try:
        assert director.set_host(host)
        now[0] = 1.5
        director.advance()
        begin(director.score, clock, "[[skrep 00:00.000 nod 2s]]")
        director.advance()
        assert director.score.owns(director.actor)
        delete(host)
        now[0] += .1
        director.advance()
        assert director.score.records[0]["reason"] == "owner_unavailable"
        assert director.score._active is None
    finally:
        director.close()
        if isValid(host):
            delete(host)
    assert not director.score.contexts
