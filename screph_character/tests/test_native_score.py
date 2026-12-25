"""Native playback signals retain a single active-clock score owner."""
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab.guided_tour.clock import ActiveClock
from screph_character.demos.scripted_score import bind_native_scores
from screph_character.score_playback import ScorePlayback
from screph_character.tests.test_score_playback import Actor


class Execution(QObject):
    presentation_event = Signal(object)

    def __init__(self, clock):
        super().__init__()
        self.clock, self.parameters, self.cleanups = clock, {}, []

    def defer(self, callback):
        self.cleanups.append(callback)


class Playback(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.state = "idle"

    def change(self, state):
        self.state = state
        self.changed.emit()


@pytest.fixture
def native(qtbot):
    now = [0.]
    execution = Execution(ActiveClock(lambda: now[0]))
    actor = Actor()
    director = execution.character = NS(execution=execution, actor=actor, active=None,
                                       scene="introduction", _live=lambda: True)
    director.score = ScorePlayback(director)
    playback = Playback()
    yield execution, director, actor, playback, now
    for cleanup in execution.cleanups:
        cleanup()


def test_native_step_transition_pause_and_completion_preserve_scene_origin(native):
    execution, director, actor, playback, now = native
    values = dict(speech_text="[[skrep 00:01.000 nod 2s]]")
    bound = bind_native_scores(execution, playback, {0: values, 1: values}, values)
    director.scene = "practice"
    playback.change("running")
    now[0] = 5.
    execution.presentation_event.emit(dict(event="practice_action_start", action_index=1))
    assert director.scene == "practice.step.0"
    now[0] = 6.
    director.score.advance()
    assert actor.calls == [("nod", pytest.approx(2.), False)]
    token = bound.handle[1]
    execution.clock.pause()
    playback.change("paused")
    now[0] += 50.
    director.score.advance()
    playback.change("running")
    execution.clock.resume()
    assert bound.handle[1] == token
    execution.presentation_event.emit(dict(event="practice_action_start", action_index=2))
    assert actor.cancelled == 1
    assert len(director.score.contexts) == 1
    assert director.score.contexts[0].started == pytest.approx(6.)
    playback.state = "finishing"
    execution.presentation_event.emit(dict(event="audio_requested"))
    assert director.scene == "practice.complete"
    assert director.score.has_scene("practice.complete")
    completion_token = bound.handle[1]
    playback.changed.emit()
    assert bound.handle[1] == completion_token
    playback.change("complete")
    assert bound.closed and bound.handle is None and not bound.connections
    assert not director.score.contexts and director.scene == "practice"
    execution.presentation_event.emit(dict(event="practice_action_start", action_index=1))
    assert not director.score.contexts


@pytest.mark.parametrize("state", ["error", "stopped", "manual", "closed"])
@pytest.mark.parametrize("started", [False, True])
def test_native_terminal_disconnects_even_before_first_step(native, state, started):
    execution, director, actor, playback, _ = native
    bound = bind_native_scores(execution, playback, {0: dict(speech_text="[[skrep 00:00.000 nod 2s]]")}, None)
    if started:
        execution.presentation_event.emit(dict(event="practice_action_start", action_index=1))
        director.score.advance()
    playback.change(state)
    assert bound.closed and not bound.connections and not director.score.contexts
    assert actor.cancelled == int(started)


def test_native_does_not_bind_without_character_or_any_authored_marks(native):
    execution, director, _, playback, _ = native
    assert bind_native_scores(execution, playback, {0: None, 1: dict(speech_text="Ordinary speech")}, None) is None
    execution.character = None
    assert bind_native_scores(execution, playback, {0: dict(speech_text="[[skrep 00:00.000 nod 2s]]")}, None) is None
    assert not execution.cleanups and not director.score.contexts
