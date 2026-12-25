"""Real Qt scheduling and finite barriers for narration during long operations."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.ros_film import action_speech
from application_test_lab.ros_film.story import screenplay, speech_entries


class Execution(QObject):
    def __init__(self):
        super().__init__()
        self.clock = ActiveClock()
        self.parameters = {}
        self.cancel_requested = False
        self.final_evidence = {}
        self.cleanup = []

    def defer(self, callback):
        self.cleanup.append(callback)

    def wait(self, predicate, label, timeout):
        assert timeout == 240
        return predicate


@pytest.mark.parametrize("scene", ["05d", "04c", "06a", "06x"])
def test_operation_starts_during_prior_speech_and_full_beat_barrier(qtbot, monkeypatch, scene):
    ex = Execution()
    voice = SimpleNamespace(busy=True, error="")
    played = []
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    def play(owner, text):
        assert owner is ex
        played.append(text)
        voice.busy = True
    monkeypatch.setattr(action_speech, "start_speaking", play)
    speech = action_speech.ActionSpeech(ex, scene)
    operation_started = True  # No yield or audio wait needed to start work.
    qtbot.wait(55)
    assert operation_started and not played and speech.timer.isActive()
    voice.busy = False  # The preceding real clip reached its end.
    qtbot.waitUntil(lambda: speech.started)
    assert len(played) == 1 and voice.busy
    finish = speech.finish()  # Work completed, but this phrase is still playing.
    ready = next(finish)
    assert not ready() and "barrier_completed_s" not in speech.row
    voice.busy = False
    qtbot.waitUntil(lambda: speech.done)
    assert ready()
    with pytest.raises(StopIteration):
        next(finish)
    assert speech.row["status"] == "completed"
    assert speech.row["barrier_completed_s"] >= max(speech.row["operation_completed_s"],
                                                   speech.row["completed_s"])
    qtbot.wait(55)
    assert len(played) == 1 and not speech.timer.isActive()


@pytest.mark.parametrize("failure", ["cancel", "audio_error", "operation_error"])
def test_deferred_phrase_never_starts_after_failure(qtbot, monkeypatch, failure):
    ex = Execution()
    voice = SimpleNamespace(busy=True, error="")
    played = []
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    monkeypatch.setattr(action_speech, "start_speaking", lambda *args: played.append(args))
    speech = action_speech.ActionSpeech(ex, "05d")
    if failure == "cancel":
        ex.cancel_requested = True
    elif failure == "audio_error":
        voice.error = "Failed actual playback"
    else:
        ex.cleanup[0]()  # Normal journey cleanup after an operation exception.
    qtbot.waitUntil(lambda: bool(speech.error))
    voice.busy = False
    qtbot.wait(55)
    assert not played and not speech.timer.isActive()
    with pytest.raises(RuntimeError):
        next(speech.finish())
    assert "barrier_completed_s" not in speech.row


def test_completed_work_does_not_skip_pending_phrase(qtbot, monkeypatch):
    ex = Execution()
    voice = SimpleNamespace(busy=True, error="")
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    monkeypatch.setattr(action_speech, "start_speaking", lambda *args: setattr(voice, "busy", True))
    speech = action_speech.ActionSpeech(ex, "06a")
    finish = speech.finish()
    ready = next(finish)
    assert not ready()
    voice.busy = False
    qtbot.waitUntil(lambda: speech.started)
    assert not ready()
    voice.busy = False
    qtbot.waitUntil(lambda: speech.done)
    with pytest.raises(StopIteration):
        next(finish)


def test_narration_disabled_does_not_add_wait(qapp, monkeypatch):
    ex = Execution()
    monkeypatch.setattr(action_speech, "narrator", lambda _: None)
    speech = action_speech.ActionSpeech(ex, "06x")
    assert list(speech.finish()) == []
    assert speech.row["status"] == "skipped_narration_disabled"


@pytest.mark.parametrize("scene", ["05d", "04c", "06a", "06x"])
def test_prepared_nyla_profile_has_no_extra_operation_phrase(qapp, monkeypatch, scene):
    ex = Execution()
    ex.parameters["screenplay_profile"] = "nyla-3.2"
    voice = SimpleNamespace(busy=True, error="")
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    monkeypatch.setattr(action_speech, "start_speaking", lambda *_: pytest.fail("Unwritten phrase"))
    with action_speech.ActionSpeech(ex, scene) as speech:
        assert list(speech.finish()) == []
        assert not speech.timer.isActive()
        assert speech.row["status"] == "not_authored_in_selected_profile"
    assert "action_speech_beats" not in ex.final_evidence
    assert voice.busy  # The normal scene narrator still owns its complete clip.


def test_prepared_profile_is_exact_frozen_main_story_and_current_stays_current():
    import json
    from application_test_lab.ros_film.story import PREPARED_NYLA, PREPARED_NYLA_SHA256
    document, digest = screenplay("nyla-3.2")
    source = PREPARED_NYLA.parent / "narration/google-job-20261011-v3-2/screenplay.json"
    if not source.is_file():
        pytest.skip("film recordings are not part of the open-source tree")
    frozen = json.loads(source.read_text(encoding="utf-8"))
    assert document["scenes"] == frozen["scenes"][:14]
    assert document["version"] == "3.2" and digest == PREPARED_NYLA_SHA256
    assert len(list(speech_entries(document))) == 14
    assert len(list(speech_entries(screenplay()[0]))) == 24
    with pytest.raises(ValueError, match="Unknown ROS screenplay profile"):
        screenplay("missing-profile")


def test_prepared_catalogue_includes_required_and_contextual_speech_in_order():
    preparation = pytest.importorskip("experiments.ros_film.prepare_narration",
                                      reason="the narration production tools are not part of this copy")
    document, _ = screenplay()
    entries = list(speech_entries(document))
    rows = preparation.film_sources()[2]
    assert len(document["scenes"]) == 14 and len(entries) == len(rows) == 24
    assert [row["scene_id"] for row in entries] == [row["scene_id"] for row in rows]
    assert [row["text"] for row in entries] == [row["text"] for row in rows]
    assert [row["scene_id"] for row in entries if ":" in row["scene_id"] and not row.get("optional")] == [
        "05d:agent_request", "04c:inspect_pipeline", "06a:save_package", "06x:start_external_ros"]
    assert sum(bool(row.get("optional")) for row in entries) == 6
    assert len(preparation.google_film_sources()[2]) == 26


def test_contextual_queue_waits_for_silence_and_finishes_only_started_clip(qapp, monkeypatch):
    ex = Execution()
    moment = [0.0]
    ex.clock = SimpleNamespace(elapsed=lambda: moment[0], paused=False)
    voice = SimpleNamespace(busy=False, error="")
    played = []
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    def play(_owner, text):
        played.append(text)
        voice.busy = True
    monkeypatch.setattr(action_speech, "start_speaking", play)
    with action_speech.ActionSpeech(ex, "06a") as speech:
        speech.tick()
        moment[0], voice.busy = 1., False
        speech.tick()
        moment[0] = 2.99
        speech.tick()
        assert len(played) == 1  # Brief quiet does not start a continuation.
        moment[0] = 3.
        speech.tick()
        assert len(played) == 2 and voice.busy
        moment[0], voice.busy = 4., False
        speech.tick()
        moment[0] = 6.
        speech.tick()
        assert len(played) == 3 and voice.busy
        moment[0] = 7.
        finish = speech.finish()
        ready = next(finish)
        assert not ready()  # Ready work does not truncate the active clip.
        moment[0], voice.busy = 8., False
        speech.tick()
        with pytest.raises(StopIteration):
            next(finish)
        assert [item["id"] for item in speech.row["continuations"]] == ["check_examples", "check_scale"]
        assert speech.row["continuations_skipped"] == ["application_logic", "missing_part"]
        assert all(item["status"] == "completed" for item in speech.row["continuations"])
        moment[0] = 1000.
        speech.tick()
        assert len(played) == 3 and not speech.timer.isActive()


def test_ready_work_skips_contextual_queue_without_waiting_for_its_text(qapp, monkeypatch):
    ex = Execution()
    moment = [0.0]
    ex.clock = SimpleNamespace(elapsed=lambda: moment[0], paused=False)
    voice = SimpleNamespace(busy=False, error="")
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    played = []
    def play(_owner, text):
        played.append(text)
        voice.busy = True
    monkeypatch.setattr(action_speech, "start_speaking", play)
    with action_speech.ActionSpeech(ex, "06a") as speech:
        speech.tick()
        moment[0], voice.busy = 1., False
        speech.tick()
        finish = speech.finish()
        ready = next(finish)
        speech.tick()
        assert ready()
        with pytest.raises(StopIteration):
            next(finish)
        assert len(played) == 1 and not speech.row["continuations"]
        assert len(speech.row["continuations_skipped"]) == 4


@pytest.mark.parametrize("corruption", [None, "order", "late", "unfinished", "missing_skip"])
def test_export_accepts_only_the_completed_contextual_prefix(corruption):
    from application_test_lab.narration import text_key
    from application_test_lab.ros_film.story import recorded_speech_entries
    document, _ = screenplay()
    rows = []
    for scene in document["scenes"]:
        for beat in scene.get("speechBeats", []):
            authored = beat.get("continuations", [])
            played = ([dict(id=authored[0]["id"], clip=text_key(authored[0]["speech"]),
                            status="completed", started_s=3., completed_s=7.)]
                      if scene["id"] == "06a" else [])
            rows.append(dict(scene=scene["id"], beat=beat["id"], clip=text_key(beat["speech"]),
                primary_completed_s=1., completed_s=7., operation_completed_s=6.,
                continuations=played, continuations_skipped=[item["id"] for item in authored[len(played):]]))
    saved = next(row for row in rows if row["scene"] == "06a")
    if corruption == "order":
        saved["continuations"][0]["id"] = "check_scale"
    elif corruption == "late":
        saved["operation_completed_s"] = 2.5
    elif corruption == "unfinished":
        saved["continuations"][0]["status"] = "speaking"
    elif corruption == "missing_skip":
        saved["continuations_skipped"] = []
    if corruption:
        with pytest.raises(ValueError):
            list(recorded_speech_entries(document, rows))
    else:
        actual = list(recorded_speech_entries(document, rows))
        assert len(actual) == 19
        assert [item["scene_id"] for item in actual if item.get("optional")] == [
            "06a:save_package:check_examples"]


def test_idle_armed_and_completion_transitions_wait_for_resume(qtbot, monkeypatch):
    ex = Execution()
    voice = SimpleNamespace(busy=False, error="")
    played = []
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    def play(owner, text):
        played.append(text)
        voice.busy = True
    monkeypatch.setattr(action_speech, "start_speaking", play)
    ex.clock.pause()
    with action_speech.ActionSpeech(ex, "06x") as speech:
        qtbot.wait(75)
        assert not speech.started and not played
        ex.clock.resume()
        qtbot.waitUntil(lambda: speech.started)
        assert len(played) == 1
        finish = speech.finish()
        ready = next(finish)
        ex.clock.pause()
        voice.busy = False
        qtbot.wait(75)
        assert not speech.done and not ready()
        ex.clock.resume()
        qtbot.waitUntil(lambda: speech.done)
        with pytest.raises(StopIteration):
            next(finish)
    assert len(played) == 1 and not speech.timer.isActive()
    assert not hasattr(ex, "ros_action_speech")


def test_operation_scope_exception_closes_before_deferred_cleanup(qtbot, monkeypatch):
    ex = Execution()
    voice = SimpleNamespace(busy=True, error="")
    played = []
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    monkeypatch.setattr(action_speech, "start_speaking", lambda *args: played.append(args))
    with pytest.raises(ValueError, match="Actual operation failed"):
        with action_speech.ActionSpeech(ex, "05d") as speech:
            assert ex.ros_action_speech is speech
            raise ValueError("Actual operation failed")
    assert speech.closed and not speech.timer.isActive()
    assert not hasattr(ex, "ros_action_speech")
    voice.busy = False
    qtbot.wait(75)
    assert not played
    # Deferred cleanup has not run yet; repeating close cannot erase a new scope.
    with action_speech.ActionSpeech(ex, "06a") as following:
        ex.cleanup[0]()
        speech.close()
        assert ex.ros_action_speech is following


def test_active_scope_rejects_another_without_touching_prior_voice(qapp, monkeypatch):
    ex = Execution()
    voice = SimpleNamespace(busy=True, error="")
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    with action_speech.ActionSpeech(ex, "05d") as speech:
        with pytest.raises(RuntimeError, match="still active"):
            action_speech.ActionSpeech(ex, "06a")
        assert ex.ros_action_speech is speech and voice.busy
        assert len(ex.final_evidence["action_speech_beats"]) == 1


@pytest.mark.parametrize("drain", ["code", "external"])
def test_finish_entry_stops_pending_timer_before_blocking_drain(qtbot, monkeypatch, drain):
    from application_test_lab.ros_film.execution import RosFilmExecution
    from PySide6.QtCore import QTimer
    ex = Execution()
    ex.done = False
    ex.timer = QTimer(ex)
    ex.selector = object()
    ex.set_host = lambda *_: None
    voice = SimpleNamespace(busy=True, error="")
    played, callbacks, visited = [], [], []
    monkeypatch.setattr(action_speech, "narrator", lambda _: voice)
    monkeypatch.setattr(action_speech, "start_speaking", lambda *args: played.append(args))
    monkeypatch.setattr(QTimer, "singleShot", lambda ms, callback: callbacks.append(callback))
    speech = action_speech.ActionSpeech(ex, "06x")
    def drain_entry():
        assert speech.closed and not speech.timer.isActive()
        assert not hasattr(ex, "ros_action_speech")
        visited.append(drain)
        return False
    if drain == "code":
        ex.ros_code_window_cleanup = SimpleNamespace(poll=drain_entry)
    else:
        ex.ros_navigation = SimpleNamespace(external=SimpleNamespace(
            jobs=SimpleNamespace(is_running=True, cancel=lambda _: drain_entry()),
            session=SimpleNamespace(request_close=lambda: None)))
    RosFilmExecution._finish(ex, "Actual operation failure")
    assert visited == [drain] and len(callbacks) == 1
    voice.busy = False
    qtbot.wait(75)
    assert not played
