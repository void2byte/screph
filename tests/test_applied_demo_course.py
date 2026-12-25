"""The course must stay independent of live Agent assignment and requests."""
from PySide6.QtCore import Qt

from application_test_lab.demonstrations import APPLIED_COURSE_IDS, demo_plan
from application_test_lab.recorded_agent_demo.contracts import load_recording
from gui.demonstration_settings import DemonstrationSettingsGroup


def test_applied_course_uses_prepared_agent_replies_and_no_live_agent_parameters():
    plan = demo_plan(APPLIED_COURSE_IDS, {"record_video": False})
    assert plan.scenario_ids == APPLIED_COURSE_IDS
    assert len(set(plan.scenario_ids)) == len(plan.scenario_ids)
    for values in plan.parameters.values():
        assert {"backend", "profile_id", "max_model_calls"}.isdisjoint(values)
    for identity in ("coins", "color", "document", "learning", "code"):
        reply = load_recording(identity)
        assert reply.evidence()["model_requests"] == 0
        assert reply.evidence()["offline"] is True
        assert reply.answer.strip()


def test_course_picker_selects_the_ordered_course_without_starting_it(qtbot, monkeypatch):
    monkeypatch.setattr("gui.demonstration_settings.missing_demo_assets", lambda: ())
    group = DemonstrationSettingsGroup()
    qtbot.addWidget(group)
    group.show()
    requests = []
    group.run_requested.connect(requests.append)
    group.all_demos.setChecked(True)
    qtbot.mouseClick(group.applied_course, Qt.MouseButton.LeftButton)
    assert not group.all_demos.isChecked()
    assert group.selected_ids() == APPLIED_COURSE_IDS
    assert not requests
    qtbot.mouseClick(group.run_button, Qt.MouseButton.LeftButton)
    assert requests == [APPLIED_COURSE_IDS]
    group.set_playback_state(True, "Playing")
    assert not group.applied_course.isEnabled()
