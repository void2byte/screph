"""Narration media positions cue deterministic poses without stealing UI input."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab.demo_humor import speech_gesture_cue
from application_test_lab.demo_humor_content import HUMOR_LINES
from screph_character.demos.scene_actions import SceneActions
from screph_character.demos.speech_actions import SpeechActions
from screph_character.action_catalog import EDITOR_ACTIONS, TARGET_ACTIONS
from screph_character.incidental_attention import IncidentalAttention
from screph_character.tests.test_editor_actions import action_actor


def test_every_authored_joke_has_a_resolvable_split_and_finite_gesture():
    for scenario_id, lines in HUMOR_LINES.items():
        execution = NS(scenario_id=scenario_id, parameters={"jokes_enabled": True})
        for line in lines:
            spoken = speech_gesture_cue(execution, line.speech_text, 40.)
            filler = speech_gesture_cue(execution, line.wait_speech, 10., wait_filler=True)
            assert 0 < spoken["onset_s"] < 40., scenario_id
            assert filler["onset_s"] == 0., scenario_id
            assert spoken["action"] in EDITOR_ACTIONS-TARGET_ACTIONS, scenario_id
            assert filler["action"] in EDITOR_ACTIONS-TARGET_ACTIONS, scenario_id


@pytest.fixture
def speech_companion(action_actor):
    _, actor, target = action_actor

    class Execution(QObject):
        presentation_event = Signal(object)

    execution = Execution()
    execution.scenario_id = "demo.agent-skills"
    execution.parameters = dict(jokes_enabled=True, narration_enabled=True, narration_locale="ru-RU")
    execution.final_evidence = {}
    attention = IncidentalAttention()
    companion = NS(execution=execution, _closed=False, _elapsed=0., _scope=None,
        director=NS(actor=actor, active=None, scene="runtime_probe", cursor_attention=NS(policy=attention),
                    score=NS(has_scene=lambda scene: False)))
    companion.scene_actions = SceneActions(companion)
    companion.speech_actions = SpeechActions(companion)
    execution.demonstration_character = companion
    yield companion, actor, target
    companion.speech_actions.stop("closed")


def test_pilot_joke_begins_only_after_its_instructional_prefix(speech_companion):
    companion, actor, _ = speech_companion
    line = HUMOR_LINES["demo.agent-skills"][0]
    cue = speech_gesture_cue(companion.execution, line.speech_text, 20.)
    assert cue["action"] == "facepalm" and 5 < cue["onset_s"] < 19
    actions = companion.speech_actions
    actions.begin(text=line.speech_text, duration_s=20., joke=cue)
    companion.scene_actions.advance()
    assert actor.editor_action._name == "explain"
    assert not any(row["action"] == "facepalm" for row in companion.scene_actions.records)
    actions.advance(cue["onset_s"]-.001)
    assert not any(row["action"] == "facepalm" for row in companion.scene_actions.records)
    actions.advance(cue["onset_s"])
    # Replacement keeps its existing recovery clock; no caller awaits the pose.
    actor.advance_frame(.31)
    companion.scene_actions.advance()
    assert actor.editor_action._name == "facepalm"
    assert companion.scene_actions.active[2]["speech_kind"] == "humor_speech"
    assert companion.scene_actions.active[2]["audio_position_s"] == pytest.approx(cue["onset_s"])


def test_filler_gesture_is_immediate_and_stops_with_its_audio(speech_companion):
    companion, actor, _ = speech_companion
    line = HUMOR_LINES["demo.agent-skills"][0]
    cue = speech_gesture_cue(companion.execution, line.wait_speech, 12., wait_filler=True)
    assert cue["action"] == "shrug" and cue["onset_s"] == 0
    companion.speech_actions.begin(text=line.wait_speech, duration_s=12., joke=cue, wait_filler=True)
    companion.scene_actions.advance()
    assert actor.editor_action._name == "shrug"
    companion.speech_actions.stop()
    assert not actor.editor_action_busy and companion.scene_actions.active is None
    companion.speech_actions.advance(10.)
    assert companion.scene_actions.pending is None


def test_semantic_input_and_held_zoom_take_priority_over_speech(speech_companion):
    companion, actor, target = speech_companion
    attention = companion.director.cursor_attention.policy
    attention.offer("click", "planned-click", now=0., duration=2., lead=.3)
    companion.speech_actions.begin(text="instruction", duration_s=20.)
    companion.scene_actions.advance()
    assert companion.scene_actions.pending and not actor.editor_action_busy
    companion.scene_actions.cancel("semantic_action")
    attention.clear()
    assert actor.present_widget(target, hold=10.)
    owner = actor.presentation.session
    companion.speech_actions.advance(8.)
    companion.scene_actions.advance()
    assert not actor.editor_action_busy and actor.presentation.session is owner
    companion.speech_actions.stop()
    assert actor.presentation.session is owner


def test_authored_score_and_authored_zoom_scene_exclude_automatic_accents(speech_companion):
    import json
    from application_test_lab.demo_authoring import default_scene, empty_script
    from application_test_lab.demo_script_catalog import scene_cards
    companion, actor, _ = speech_companion
    companion.scene_actions.queue("runtime_probe", "before", "coffee")
    companion.scene_actions.advance()
    token = actor.editor_action.run_id
    companion.speech_actions.begin(text="instruction", duration_s=20.)
    assert actor.editor_action.run_id == token and actor.editor_action._name == "coffee"
    companion.speech_actions.stop()
    assert actor.editor_action.run_id == token and actor.editor_action_busy
    companion.scene_actions.cancel("completed")
    document = empty_script(companion.execution.scenario_id)
    card = next(card for card in scene_cards(companion.execution.scenario_id) if card.key == "runtime_probe")
    document["scenes"][card.key] = default_scene(card)
    host = {"class": "QWidget", "name": ""}
    document["scenes"][card.key]["gestures"] = [dict(kind="zoom", id="0"*32,
        at_seconds=0., seconds=2., host=host, scale=2., hold_seconds=3.,
        target=dict(host=host, path=[dict({"class": "QLineEdit", "name": ""}, index=0)]))]
    companion.execution.parameters["demo_script"] = json.dumps(document)
    companion.speech_actions.begin(text="instruction", duration_s=20.)
    companion.speech_actions.advance(8.)
    assert companion.scene_actions.pending is None


@pytest.mark.parametrize("terminal", ["stop", "end"])
def test_real_narration_lifecycle_drives_source_position_not_request_time(speech_companion, monkeypatch, tmp_path, terminal):
    from application_test_lab import narration, narration_checks
    companion, actor, _ = speech_companion

    class Player(QObject):
        positionChanged = Signal(int)
        def __init__(self, parent):
            super().__init__(parent)
            self.value = 0
            self.positionChanged.connect(lambda value: setattr(self, "value", value))
        def position(self):
            return self.value
        def duration(self):
            return 20000
        def mediaStatus(self):
            return NS(name="EndOfMedia")

    class Audio(QObject):
        started = Signal()
        finished = Signal()
        def __init__(self, parent):
            super().__init__(parent)
            self.player, self.busy, self.error = Player(self), False, ""
            self.output = NS(isMuted=lambda: False, volume=lambda: 1.)
            self._started = False
        def play(self, path):
            self.busy = True
        def pause(self):
            pass
        def resume(self):
            pass
        def stop(self):
            self.busy = False

    monkeypatch.setattr(narration, "AudioDescription", Audio)
    monkeypatch.setattr(narration, "narration_asset", lambda text, **kw: tmp_path/"pilot.wav")
    monkeypatch.setattr(narration_checks, "duration_expectation", lambda path: dict(duration_s=20., source="wav_frames"))
    execution = companion.execution
    voice = execution.demo_narration = narration.DemoNarration(execution, text_resolver=lambda text, locale: text)
    line = HUMOR_LINES[execution.scenario_id][0]
    voice.play(line.speech_text)
    assert companion.scene_actions.pending is None
    voice.audio._started = True
    voice.audio.started.emit()
    assert companion.scene_actions.pending[0]["action"] == "explain"
    onset = speech_gesture_cue(execution, line.speech_text, 20.)["onset_s"]
    voice.pause()
    voice.audio.player.positionChanged.emit(round((onset+1)*1000))
    assert companion.scene_actions.pending is None
    voice.resume()
    voice.audio.player.positionChanged.emit(round((onset+.1)*1000))
    assert companion.scene_actions.pending[0]["action"] == "facepalm"
    companion.scene_actions.advance()
    assert actor.editor_action._name == "facepalm" and actor.editor_action_busy
    if terminal == "stop":
        voice.stop()
    else:
        voice.audio.busy = False
        voice.audio.player.value = 20000
        voice.audio.finished.emit()
        assert not voice.error
    assert companion.scene_actions.pending is None and not actor.editor_action_busy
    voice.audio.player.positionChanged.emit(19000)
    assert companion.scene_actions.pending is None
