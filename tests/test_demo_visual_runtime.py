"""Source state and narration survive optional, finite element enlargements."""
from math import ceil
from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QPushButton, QWidget

from application_test_lab.demo_visual_cues import VisualCue
from application_test_lab.demo_visual_runtime import run_visual_cues
from application_test_lab.execution import ScenarioExecution
from application_test_lab.guided_tour.clock import ActiveClock


def execution(qtbot, *, character=False):
    host = QWidget()
    host.setObjectName("accentTestHost")
    host.resize(900, 640)
    button = QPushButton("Verified result", host)
    button.setObjectName("accentResult")
    button.setGeometry(120, 110, 150, 40)
    host.show()
    qtbot.addWidget(host)
    ex = ScenarioExecution()
    ex.host, ex.clock = host, ActiveClock()
    ex.scenario_id = "demo.test-visual-accent"
    ex.parameters = {"character_enabled": character, "editor_mode": False}
    ex.final_evidence = {}
    ex.waiting = None
    ex.cancel_requested = False
    ex.demo_narration = NS(busy=True, pause=lambda: pytest.fail("Accent paused narration"))
    ex._wait = lambda predicate, label, seconds: NS(check=predicate, timeout=seconds)
    actor = None
    if character:
        from screph_character.robot_actor import RobotActor
        actor = RobotActor(host)
        actor.timer.stop()
        actor.show()
        ex.demonstration_character = NS(_sync_host=lambda: None, director=NS(actor=actor),
                                       scene_actions=NS(cancel=lambda _reason: None))
    return ex, button, actor


@pytest.mark.parametrize("character", [False, True])
def test_default_accent_reuses_zoom_and_leaves_source_voice_and_clock_live(qtbot, monkeypatch, character):
    from application_test_lab import demo_editor, demo_visual_cues, demo_visual_runtime
    ex, button, actor = execution(qtbot, character=character)
    now = [10.]
    monkeypatch.setattr(demo_editor, "monotonic", lambda: now[0])
    monkeypatch.setattr(demo_visual_runtime, "monotonic", lambda: now[0])
    monkeypatch.setitem(demo_visual_cues.SCENE_VISUAL_CUES, ex.scenario_id,
                        (VisualCue("result", "after", button.objectName()),))
    geometry = button.geometry()
    flow = run_visual_cues(ex, "result", "after")
    checkpoint = next(flow)
    assert not checkpoint.check()
    now[0] += .3
    assert checkpoint.check()
    checkpoint = next(flow)
    session = ex.demo_editor
    session.timer.stop()
    if actor is None:
        session.zoom.set_live(False)
    assert session.zoom.busy and not ex.clock.paused and ex.demo_narration.busy
    expected = session._replay["expected_seconds"]
    for _ in range(ceil(expected / .05) + 2):
        now[0] += .05
        (actor.advance_frame if actor else session.zoom.advance_frame)(.05)
        if checkpoint.check():
            break
    else:
        pytest.fail("Element did not return within its finite budget")
    with pytest.raises(StopIteration):
        next(flow)
    row = ex.final_evidence["demo_visual_accents"][-1]
    assert row["status"] == "completed" and row["duration_matches"]
    assert row["character"] is character
    assert row["expected_seconds"] == pytest.approx(3.8 if character else 3.0)
    assert ex.final_evidence["demo_gestures"][-1]["source"] == "scene_visual_accent"
    assert button.geometry() == geometry and button.isVisible() and button.isEnabled()
    assert session.scene is None and not session.pending and not ex.clock.paused
    assert ex.demo_narration.busy
    ex.finishing.emit()
    if actor:
        actor.stop()


def test_accent_waits_for_delayed_parent_reflow_before_capturing(qtbot, monkeypatch):
    from application_test_lab import demo_visual_cues, demo_visual_runtime
    ex, button, _ = execution(qtbot)
    now = [10.]
    monkeypatch.setattr(demo_visual_runtime, "monotonic", lambda: now[0])
    monkeypatch.setitem(demo_visual_cues.SCENE_VISUAL_CUES, ex.scenario_id,
                        (VisualCue("result", "after", button.objectName()),))
    flow = run_visual_cues(ex, "result", "after")
    checkpoint = next(flow)
    assert not checkpoint.check() and ex.demo_editor.zoom is None
    now[0] += .2
    button.move(170, 150)
    assert not checkpoint.check()
    now[0] += .2
    assert not checkpoint.check() and ex.demo_editor.zoom is None
    now[0] += .06
    assert checkpoint.check()
    next(flow)
    assert ex.demo_editor.zoom._source.topLeft().toPoint() == button.pos()
    ex.demo_editor.close()
    flow.close()
    ex.finishing.emit()


def test_missing_accent_target_is_reported_without_creating_a_replay(qtbot, monkeypatch):
    from application_test_lab import demo_visual_cues
    ex, _, _ = execution(qtbot)
    monkeypatch.setitem(demo_visual_cues.SCENE_VISUAL_CUES, ex.scenario_id,
                        (VisualCue("result", "after", "absentResult"),))
    assert list(run_visual_cues(ex, "result", "after")) == []
    assert ex.final_evidence["demo_visual_accents"][-1]["reason"] == "target_unavailable"
    assert not hasattr(ex, "demo_editor")


def test_authored_gestures_replace_default_element_accents(qtbot, monkeypatch):
    from application_test_lab import demo_authoring, demo_visual_cues
    ex, button, _ = execution(qtbot)
    monkeypatch.setitem(demo_visual_cues.SCENE_VISUAL_CUES, ex.scenario_id,
                        (VisualCue("result", "after", button.objectName()),))
    monkeypatch.setattr(demo_authoring, "scene_edit", lambda *_: {"gestures": [{"kind": "cursor"}]})
    assert list(run_visual_cues(ex, "result", "after")) == []
    assert ex.final_evidence["demo_visual_accents"][-1]["reason"] == "authored_choreography"
    assert not hasattr(ex, "demo_editor")


@pytest.mark.parametrize("path", ["scene", "guided"])
def test_element_accent_waits_for_real_action_and_its_result_check(qtbot, monkeypatch, path):
    from application_test_lab import demo_authoring, demo_visual_runtime, narration
    from application_test_lab.demo_script_runtime import run_scene
    from application_test_lab.guided_tour.execution import present_step_action
    ex, button, _ = execution(qtbot)
    events = []
    button.clicked.connect(lambda: events.append("clicked"))
    ex.overlay = NS(description_finished=NS(emit=lambda: None))
    monkeypatch.setattr(demo_authoring, "scene_edit", lambda *_: None)
    monkeypatch.setattr(demo_authoring, "rendered_scene", lambda *_, **__: {
        "commands": [{"kind": "narration"}, {"kind": "action"}]})
    monkeypatch.setattr(narration, "start_speaking", lambda *_: None)
    monkeypatch.setattr(narration, "finish_speaking", lambda *_, **__: iter(()))

    def action():
        yield "pending-operation"
        button.click()
        assert events == ["clicked"]
        events.append("result-checked")

    def accent(_ex, scene, phase):
        assert events == ["clicked", "result-checked"]
        assert scene == "result" and phase == "after"
        events.append("zoom")
        yield "zoom-return"

    monkeypatch.setattr(demo_visual_runtime, "run_visual_cues", accent)
    flow = (run_scene(ex, "result", action) if path == "scene" else
            present_step_action(ex, {"id": "result", "narration": ""}, action, visible=True))
    assert next(flow) == "pending-operation" and not events
    assert next(flow) == "zoom-return"
    with pytest.raises(StopIteration):
        next(flow)
    assert events == ["clicked", "result-checked", "zoom"]
    ex.finishing.emit()


def test_pre_action_element_accent_is_rejected(qtbot):
    ex, _, _ = execution(qtbot)
    with pytest.raises(ValueError, match="after"):
        list(run_visual_cues(ex, "result", "before"))
    with pytest.raises(ValueError, match="follow"):
        VisualCue("result", "before", "accentResult")
    ex.finishing.emit()
