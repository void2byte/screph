"""Acceptance rejects clicks unsupported by saved CV or independent live pixels."""

import copy

import pytest

from application_test_lab.journeys import explorer_demo as demo
from application_test_lab.journeys.explorer_demo_content import INTRO_SPEECH, SCENES, SCENARIO_ID
from application_test_lab.narration import text_key


def _trace():
    return {"format": "screph.explorer-demo-trace.v1", "observations": [], "actuation": [
        {"action": "move", "payload": {"area": [350, 240, 180, 30], "point": [440, 255]}},
        {"action": "click", "payload": {"area": [350, 240, 180, 30], "point": [440, 255],
                                         "button": "left", "clicks": 1}},
    ]}


@pytest.fixture
def runtime_items(monkeypatch):
    items = [{"kind": "folder", "bbox_xyxy": [350, 240, 530, 270]}]
    monkeypatch.setattr(demo, "runtime_items", lambda *args: items)
    return items


def test_recorded_click_requires_same_cv_geometry_and_visible_folder(runtime_items):
    oracle = [{"name": "18 Demo folder", "box": [340, 238, 550, 34]}]
    result = demo.validate_click_trace(_trace(), {}, None, oracle)
    assert result["passed"]
    assert result["actuation_mode"] == "record"
    assert result["selected_folder"] == "18 Demo folder"


def test_static_or_unrelated_click_is_rejected(runtime_items):
    trace = _trace()
    trace["actuation"][1]["payload"].update(area=[50, 40, 180, 30], point=[140, 55])
    with pytest.raises(ValueError, match="saved-project CV geometry"):
        demo.validate_click_trace(trace, {}, None, [{"name": "folder", "box": [50, 40, 180, 30]}])
    with pytest.raises(ValueError, match="independently observed"):
        demo.validate_click_trace(_trace(), {}, None, [{"name": "folder", "box": [350, 350, 180, 30]}])


def test_missing_oracle_does_not_turn_recording_into_a_pass(runtime_items):
    with pytest.raises(demo.PrerequisiteUnavailable, match="oracle"):
        demo.validate_click_trace(_trace(), {}, None, [])
    trace = copy.deepcopy(_trace())
    trace["actuation"].append(trace["actuation"][1])
    with pytest.raises(ValueError, match="exactly one"):
        demo.validate_click_trace(trace, {}, None, [{"name": "folder", "box": [350, 240, 180, 30]}])


def test_demo_catalog_and_authored_speech_share_exact_reachable_text():
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.narration_catalog import source_texts
    definition = next(row for row in DEMONSTRATIONS if row.scenario_id == SCENARIO_ID)
    assert definition.speech_text == INTRO_SPEECH
    texts = source_texts()
    assert text_key(INTRO_SPEECH) in texts
    for _title, visible, spoken in SCENES.values():
        assert visible.strip() and spoken.strip()
        assert text_key(spoken) in texts
        for text in (visible, spoken):
            assert not any(word in text.casefold() for word in ("демонстрац", "запись видео", "видеозапис"))
    plan = demo_plan((SCENARIO_ID,), {})
    assert plan.parameters[SCENARIO_ID]["backend"] == "codex"
    assert plan.parameters[SCENARIO_ID]["record_video"]


def test_cleanup_failure_invalidates_successful_movie_report(qtbot, tmp_path):
    import json
    from types import SimpleNamespace
    ex = demo.ExplorerDemoExecution(SimpleNamespace(workspace_root=tmp_path), scenario_id=SCENARIO_ID,
        parameters={}, journey=lambda execution: iter(()), prepare=False)
    ex.output.mkdir(parents=True)
    report = ex.output / "tour-report.json"
    report.write_text(json.dumps({"status": "passed"}), encoding="utf-8")
    def fail_cleanup():
        raise RuntimeError("Owned detached Code instances did not stop")
    ex.defer(fail_cleanup)
    ex._finish()
    recorded = json.loads(report.read_text(encoding="utf-8"))
    assert ex.done
    assert recorded["status"] == "failed"
    assert "cleanup failed" in recorded["error"]
    ex.deleteLater()


def test_detached_code_stops_before_canvas_restores_settings(qtbot, tmp_path):
    from types import SimpleNamespace

    order = []
    class Sessions:
        closed = False
        def close(self):
            if not self.closed:
                self.closed = True
                order.append("code_stopped")

    sessions = Sessions()
    def restore_canvas():
        assert sessions.closed, "Code still owns the shared settings store"
        order.append("canvas_restored")

    ex = demo.ExplorerDemoExecution(SimpleNamespace(workspace_root=tmp_path), scenario_id=SCENARIO_ID,
        parameters={}, journey=lambda execution: iter(()), prepare=False)
    ex.output.mkdir(parents=True)
    ex.owned_code_sessions = sessions
    ex.scene = SimpleNamespace(close=restore_canvas)
    ex.defer(sessions.close)
    ex._finish()
    assert ex.done
    assert order == ["code_stopped", "canvas_restored"]
    ex.deleteLater()
