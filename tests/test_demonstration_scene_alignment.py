"""Narration must describe the current surface, without executing external jobs."""
from types import SimpleNamespace

import pytest

from application_test_lab.guided_tour.execution import present_step_action
from application_test_lab.guided_tour.scenario import load, validate


@pytest.mark.parametrize("phase,visible", [
    ("during_action", True), ("after_action", True), ("after_action", False),
])
def test_action_phase_keeps_speech_on_its_surface(monkeypatch, phase, visible):
    from application_test_lab import narration
    events = []
    monkeypatch.setattr(narration, "start_speaking", lambda _ex, text: events.append(("voice", text)))
    def finish(_ex, **_kwargs):
        events.append(("wait",))
        yield "audio-barrier"
    monkeypatch.setattr(narration, "finish_speaking", finish)
    def action():
        events.append(("opening",))
        yield "loading"
        events.append(("visible",))
    ex = SimpleNamespace(parameters={},
                         overlay=SimpleNamespace(description_finished=SimpleNamespace(emit=lambda: None)))
    step = {"id": "test-open", "narration": "full", "website_narration": "short", "narration_phase": phase}
    assert list(present_step_action(ex, step, action, visible=visible, website=True)) == ["loading", "audio-barrier"]
    expected = [("opening",), ("visible",)]
    if visible:
        expected.insert(0 if phase == "during_action" else 2, ("voice", "short"))
    assert events == [*expected, ("wait",)]


def test_failed_file_open_never_announces_success(monkeypatch):
    from application_test_lab import narration
    speech = []
    monkeypatch.setattr(narration, "start_speaking", lambda *_: speech.append(True))
    def failed_open():
        yield None
        raise RuntimeError("file unavailable")
    step = {"id": "test-open", "narration": "Opened", "narration_phase": "after_action"}
    with pytest.raises(RuntimeError, match="file unavailable"):
        list(present_step_action(SimpleNamespace(parameters={}), step, failed_open, visible=True))
    assert not speech


def test_scenario_rejects_unknown_or_unreachable_narration_phase():
    story = load()
    story["steps"][0]["narration_phase"] = "immediate-success"
    with pytest.raises(ValueError):
        validate(story)
    story["steps"][0].pop("narration_phase")
    next(step for step in story["steps"] if step["gate"])["narration_phase"] = "after_action"
    with pytest.raises(ValueError):
        validate(story)

def test_code_file_inspections_open_one_exact_file(tmp_path):
    from application_test_lab.guided_tour.project_code import ProjectCodeChapter
    chapter = object.__new__(ProjectCodeChapter)
    chapter.root, chapter.descriptor = tmp_path, tmp_path / "project.json"
    chapter.task_path = tmp_path / "DEMO_TASK.md"
    chapter.delivery = {"canonical": tmp_path / "source.json", "result_manifest": tmp_path / "result.json",
                        "modules": {"template": "cv_methods/template.py"}}
    opened = []
    def show_file(path):
        opened.append(path)
        yield None
    chapter.show_file = show_file
    expected = {"GT-602": tmp_path / "AGENT_INSTRUCTIONS.md", "GT-603": chapter.descriptor,
                "GT-608": chapter.delivery["canonical"], "GT-604": tmp_path / "CV_METHODS.md",
                "GT-609": chapter.delivery["result_manifest"], "GT-610": tmp_path / "cv_delivery.json",
                "GT-611": tmp_path / "cv_methods/template.py", "GT-612": chapter.task_path}
    # The dispatcher contains these bound methods but does not invoke them here.
    for identity, path in expected.items():
        opened.clear()
        list(chapter.run(identity))
        assert opened == [path]
    story = load(chapter="project_code")
    inspect_ids = set(expected) | {"GT-601"}
    assert {s["id"] for s in story["steps"] if s.get("narration_phase") == "after_action"} == inspect_ids
    assert next(s for s in story["steps"] if s["id"] == "GT-605")["requires_steps"] == ["GT-612"]

def test_custom_demo_stops_speech_before_recording_and_worker_cleanup(monkeypatch):
    from application_test_lab.journeys.base import LiveJourneyExecution
    from application_test_lab.journeys.custom_method_demo import CustomMethodDemoExecution
    events = []
    monkeypatch.setattr(LiveJourneyExecution, "_finish", lambda *a, **k: events.append("base"))
    ex = CustomMethodDemoExecution.__new__(CustomMethodDemoExecution)
    ex.done = False
    ex.demo_narration = SimpleNamespace(stop=lambda: events.append("voice-stop"))
    ex.recording = SimpleNamespace(close=lambda: events.append("recording-close"))
    ex._finish("cancelled")
    assert events == ["voice-stop", "recording-close", "base"]


def test_cancelled_demo_does_not_start_late_modal_description():
    from application_test_lab.journeys.custom_method_demo import CustomMethodDemoExecution
    ex = CustomMethodDemoExecution.__new__(CustomMethodDemoExecution)
    ex.done, ex.cancel_requested = False, True
    with pytest.raises(RuntimeError, match="cancelled"):
        ex.begin_description("code.editor")


def test_annotation_cancel_stops_voice_before_draining_jobs(monkeypatch):
    from application_test_lab.journeys.base import LiveJourneyExecution
    from application_test_lab.journeys.agent_annotation_execution import AgentAnnotationExecution
    events = []
    monkeypatch.setattr(LiveJourneyExecution, "_finish", lambda *a, **k: events.append("base"))
    ex = AgentAnnotationExecution.__new__(AgentAnnotationExecution)
    ex.done = False
    ex.timer = SimpleNamespace(stop=lambda: events.append("timer-stop"))
    ex.demo_narration = SimpleNamespace(stop=lambda: events.append("voice-stop"))
    ex._finish("cancelled")
    assert events == ["voice-stop", "timer-stop", "base"]
