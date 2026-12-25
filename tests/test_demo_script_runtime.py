"""Scene ordering, active time and native text/timing boundaries without live runs."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from application_test_lab import demo_authoring, narration
from application_test_lab.demo_script_runtime import SceneCommands, active_hold, run_scene
from application_test_lab.guided_tour.clock import ActiveClock
from ui_common.demo_timing import DemoTiming


def setup_runtime(monkeypatch, *, commands=None, minimum=0, timing=None, enabled=True):
    now, events, cleanup = [0.0], [], []
    values = {"title": "Edited title", "visual_text": "Visible authored text", "speech_text": "Spoken authored text",
              "result_text": "", "result_speech": "", "minimum_seconds": minimum, "timing": timing or {},
              "agent_notes": "Private developer notes", "commands": commands or [{"kind": "narration"}, {"kind": "action"}]}
    monkeypatch.setattr(demo_authoring, "scene_edit", lambda _ex, _key: deepcopy(values))
    monkeypatch.setattr(demo_authoring, "rendered_scene", lambda _ex, _key, defaults=None: deepcopy(values))
    cursor = NS(timing=DemoTiming())
    presentation = NS(timing=DemoTiming(), cursor=cursor, panel_focus=NS(timing=DemoTiming()),
                      present=lambda title, text: events.append(("caption", title, text)))
    voice = NS(busy=False)
    def wait(predicate, label, seconds, *, expected_duration_s=None):
        return NS(predicate=predicate, label=label, seconds=seconds, expected_duration_s=expected_duration_s)
    ex = NS(parameters={"narration_enabled": enabled}, scenario_id="demo.program-overview",
            clock=ActiveClock(now=lambda: now[0]), cancel_requested=False, presentation=presentation,
            cursor=cursor, wait=wait, final_evidence={}, defer=lambda callback: cleanup.append(callback),
            recording=NS(current={}), demo_narration=None)
    def start(execution, text):
        if execution.parameters["narration_enabled"]:
            assert not voice.busy
            voice.busy = True
            events.append(("speech", text))
    def finish(execution, *, completed=None):
        if voice.busy:
            yield wait(lambda: not voice.busy, "audio", 240)
        if completed:
            completed()
    monkeypatch.setattr(narration, "start_speaking", start)
    monkeypatch.setattr(narration, "finish_speaking", finish)
    return ex, values, now, voice, events, cleanup


def drain(flow, now, voice):
    for waiting in flow:
        if waiting is None:
            continue
        if waiting.label == "audio":
            now[0] += 2
            voice.busy = False
        while not waiting.predicate():
            now[0] += .25


@pytest.mark.parametrize("after", [False, True])
def test_one_action_and_authored_voice_order(monkeypatch, after):
    commands = [{"kind": "action"}, {"kind": "narration"}] if after else None
    ex, values, now, voice, events, _ = setup_runtime(monkeypatch, commands=commands)
    def action():
        events.append(("action", voice.busy))
        yield None
        return "real result"
    flow = run_scene(ex, "scene", action, present=lambda current: ex.presentation.present(current["title"], current["visual_text"]))
    drain(flow, now, voice)
    assert ("action", not after) in events
    assert events.count(("speech", values["speech_text"])) == 1
    evidence = ex.final_evidence["demo_script_scenes"][0]
    assert [row["kind"] for row in evidence["commands"]] == (["action", "narration"] if after else ["narration", "action"])
    assert evidence["visual_text"] != evidence["speech_text"]
    assert "Private developer notes" not in str(evidence) + str(events)
    assert [row["kind"] for row in ex.recording.current["script_commands"]] == [row["kind"] for row in evidence["commands"]]


def test_caption_waits_for_both_clips_then_original_action(monkeypatch):
    commands = [{"kind": "narration"}, {"kind": "caption", "text": "Caption visible", "speech_text": "Caption spoken", "seconds": .5},
                {"kind": "action"}, {"kind": "pause", "seconds": 1}]
    ex, _, now, voice, events, _ = setup_runtime(monkeypatch, commands=commands)
    def action():
        assert not voice.busy
        events.append(("action",))
        yield None
    drain(run_scene(ex, "scene", action), now, voice)
    assert events == [("speech", "Spoken authored text"), ("caption", "Edited title", "Caption visible"),
                      ("speech", "Caption spoken"), ("action",)]
    assert not voice.busy
    assert now[0] == 5.5


def test_disabled_narration_has_no_audio_but_keeps_minimum(monkeypatch):
    ex, _, now, voice, events, _ = setup_runtime(monkeypatch, enabled=False, minimum=5)
    def action():
        now[0] += 1
        yield None
    drain(run_scene(ex, "scene", action), now, voice)
    assert not [event for event in events if event[0] == "speech"]
    assert ex.final_evidence["demo_script_scenes"][0]["duration_active_s"] == 5


def test_minimum_does_not_truncate_a_long_action_or_clip(monkeypatch):
    ex, _, now, voice, _, _ = setup_runtime(monkeypatch, minimum=1)
    def action():
        now[0] += 8
        yield None
    drain(run_scene(ex, "scene", action), now, voice)
    assert now[0] == 10
    assert not voice.busy


def test_authored_commands_do_not_narrate_hidden_preparation_steps(monkeypatch):
    from application_test_lab.guided_tour.execution import present_step_action
    ex, _, now, voice, events, _ = setup_runtime(monkeypatch, minimum=30)
    ex.parameters["demo_script"] = "edited snapshot"
    ex.overlay = NS(description_finished=NS(emit=lambda: None))
    step = {"id": "GT-prepare", "title": "Preparation", "narration": "Full speech",
            "website_narration": "Short speech"}

    def action():
        events.append(("preparation",))
        yield None

    drain(present_step_action(ex, step, action, visible=False, website=True), now, voice)
    assert events == [("preparation",)]
    assert now[0] == 0
    assert not ex.final_evidence


def test_finishing_commands_keeps_recording_for_the_callers_result_hold(monkeypatch):
    from application_test_lab.journeys.custom_method_demo import CustomMethodDemoExecution
    ex, _, now, voice, events, _ = setup_runtime(monkeypatch)
    ex._description_scene = SceneCommands(ex, "scene")
    drain(ex._description_scene.before_action(), now, voice)
    frames = []
    recording = ex.recording
    recording.end_step = lambda: setattr(recording, "current", None)
    drain(CustomMethodDemoExecution.finish_description(ex), now, voice)
    assert not voice.busy
    assert recording.current is not None
    # The existing caller still owns a visible result hold before its boundary.
    frames.append(recording.current["script_commands"][-1]["kind"])
    recording.end_step()
    assert frames == ["action"] and recording.current is None


def test_active_hold_excludes_user_pause_and_remains_cancellable(monkeypatch):
    ex, _, now, _, _, _ = setup_runtime(monkeypatch)
    flow = active_hold(ex, 3)
    waiting = next(flow)
    now[0] += 1
    ex.clock.pause()
    now[0] += 1000
    assert not waiting.predicate()
    assert waiting.seconds == float("inf")
    assert waiting.expected_duration_s == 3
    ex.clock.resume()
    now[0] += 2
    assert waiting.predicate()
    with pytest.raises(StopIteration):
        next(flow)
    cancelled = next(active_hold(ex, 2))
    ex.cancel_requested = True
    with pytest.raises(RuntimeError, match="cancelled"):
        cancelled.predicate()


@pytest.mark.parametrize("exit_mode", ["error", "close"])
def test_absolute_timing_reaches_all_owners_and_restores(monkeypatch, exit_mode):
    ex, _, now, voice, _, _ = setup_runtime(monkeypatch, timing={"pointer_move": 3, "feedback": .25})
    ex.timing = DemoTiming.for_pace(speed_percent=200)
    owners = [ex, ex.presentation, ex.cursor, ex.presentation.panel_focus]
    original = [owner.timing for owner in owners]
    def action():
        assert all(owner.timing.pointer_move == 3 and owner.timing.feedback == .25 for owner in owners)
        assert all("scene" in owner.timing.override_reason for owner in owners)
        yield None
        raise RuntimeError("action failure")
    flow = run_scene(ex, "scene", action)
    next(flow)
    if exit_mode == "close":
        flow.close()
    else:
        with pytest.raises(RuntimeError, match="action failure"):
            next(flow)
    assert [owner.timing for owner in owners] == original


def test_cancellation_before_action_cannot_repeat_or_execute_it(monkeypatch):
    commands = [{"kind": "pause", "seconds": 1}, {"kind": "narration"}, {"kind": "action"}]
    ex, _, _, _, events, _ = setup_runtime(monkeypatch, commands=commands)
    def action():
        events.append(("action",))
        yield None
    flow = run_scene(ex, "scene", action)
    next(flow)
    ex.cancel_requested = True
    with pytest.raises(RuntimeError, match="cancelled"):
        next(flow)
    assert not events


def test_split_scene_runs_suffix_once_and_restores_at_boundary(monkeypatch):
    commands = [{"kind": "action"}, {"kind": "pause", "seconds": 1}, {"kind": "narration"}]
    ex, _, now, voice, events, cleanup = setup_runtime(monkeypatch, commands=commands, timing={"drag": 4})
    original = ex.presentation.timing
    scene = SceneCommands(ex, "scene")
    assert list(scene.before_action()) == []
    assert ex.presentation.timing.drag == 4
    events.append(("original action",))
    drain(scene.after_action(), now, voice)
    assert events == [("original action",), ("speech", "Spoken authored text")]
    for callback in cleanup:
        callback()
    assert ex.presentation.timing is original
    with pytest.raises(RuntimeError, match="already started"):
        list(scene.before_action())
    with pytest.raises(RuntimeError, match="already completed"):
        list(scene.after_action())
    assert events.count(("speech", "Spoken authored text")) == 1


def test_native_practice_duration_overrides_are_absolute_and_finite():
    from screen_selector.cv.practice.demo_playback import DemoPlayback
    native = NS(speed=2, action_pause_percent=150, timing_overrides={}, timing_override_reason="", cursor=NS())
    native._timing = lambda: DemoPlayback._timing(native)
    original = native._timing()
    DemoPlayback.set_timing_overrides(native, {"pointer_move": 7, "feedback": .1}, reason="Authored practice scene")
    assert native._timing().pointer_move == 7
    assert native.cursor.timing.feedback == .1
    assert native._timing().before_click == original.before_click
    with pytest.raises(ValueError):
        DemoPlayback.set_timing_overrides(native, {"operation_timeout": 1}, reason="invalid")
    with pytest.raises(ValueError):
        DemoPlayback.set_timing_overrides(native, {"drag": float("nan")}, reason="invalid")
    DemoPlayback.set_timing_overrides(native, {}, reason="")
    assert native._timing() == original


def test_unknown_focus_cannot_dispatch_an_arbitrary_qt_call(monkeypatch):
    ex, _, now, voice, events, _ = setup_runtime(monkeypatch, commands=[
        {"kind": "narration"}, {"kind": "focus", "target": "selector.close"}, {"kind": "action"}],
        timing={"feedback": 2})
    ex.selector = NS()
    original = ex.presentation.timing
    def action():
        events.append(("action",))
        yield None
    with pytest.raises(ValueError, match="Unknown overview focus"):
        drain(run_scene(ex, "scene", action), now, voice)
    assert ("action",) not in events
    assert ex.presentation.timing is original


def test_edited_audio_resolves_the_new_speech_text(monkeypatch):
    ex, _, _, _, _, _ = setup_runtime(monkeypatch)
    resolved, played = [], []
    monkeypatch.setattr(narration, "narration_asset", lambda text, *, root, locale: resolved.append(text) or "new-verified-clip.wav")
    from application_test_lab import narration_checks
    monkeypatch.setattr(narration_checks, "duration_expectation", lambda _path: {"duration_s": 1.})
    native = NS(execution=ex, busy=False, locale="ru-RU", text_resolver=None, asset_directory=None,
                audio=NS(play=played.append), _pause_reasons=set())
    narration.DemoNarration.play(native, "New authored speech")
    assert resolved == ["New authored speech"]
    assert played == ["new-verified-clip.wav"]
    assert native.text == "New authored speech"


def test_practice_internal_edits_reach_native_speech_and_visible_consumer(monkeypatch):
    from application_test_lab.journeys.cv_demonstration import _practice_text_adapter
    from screen_selector.cv.practice import demonstration
    source = {"introduction": "Original intro", "step": lambda _item: "Original step", "complete": "Original complete"}
    monkeypatch.setattr(demonstration, "narration_texts", lambda _exercise: source)
    edits = {"practice.step.0": {"title": "Edited native title", "visual_text": "Visible native instruction",
                                 "speech_text": "Spoken native instruction"},
             "practice.complete": {"title": "Edited result title", "visual_text": "Visible native result",
                                   "speech_text": "Spoken native result"}}
    monkeypatch.setattr(demo_authoring, "scene_edit", lambda _ex, key: edits.get(key))
    callbacks, assigned, status, titles = [], [], [], []
    playback = NS(steps=(("mode", None), ("method", None)), index=0, state="running",
                  changed=NS(connect=callbacks.append),
                  set_narration=lambda voice, texts: assigned.append((voice, texts)))
    demo = NS(playback=playback, windowTitle=lambda: "Original title", setWindowTitle=titles.append,
              status=NS(setText=status.append), description=NS(setText=lambda text: None))
    ex = NS(parameters={"narration_enabled": False}, final_evidence={})
    _practice_text_adapter(ex, demo, NS())
    assert assigned[0][0] is None
    assert assigned[0][1]["step"](("mode", None)) == "Spoken native instruction"
    assert status[-1] == "Visible native instruction"
    assert titles[-1] == "Edited native title"
    playback.index = 1
    assert assigned[0][1]["step"](("method", None)) == "Original step"
    playback.state = "complete"
    callbacks[0]()
    assert assigned[0][1]["complete"] == "Spoken native result"
    assert status[-1] == "Visible native result"
    assert [row["scene"] for row in ex.final_evidence["demo_script_scenes"]] == ["practice.step.0", "practice.complete"]


def test_slow_practice_presentation_adds_time_without_changing_native_watchdog():
    from application_test_lab.journeys.cv_demonstration import _practice_completion_budget
    from screen_selector.cv.practice.demo_playback import DemoPlayback
    playback = NS(speed=1, action_pause_percent=100, steps=[None] * 12,
                  timing_overrides={"pointer_move": 30, "feedback": 30},
                  timing_override_reason="Slow authored gestures")
    playback._timing = lambda: DemoPlayback._timing(playback)
    assert _practice_completion_budget(playback) > 2000
    playback.timing_overrides = {}
    assert _practice_completion_budget(playback) == 360
