"""The educational route is discoverable without model or audio prerequisites."""
from types import SimpleNamespace

from application_test_lab.agent_skills_demo.content import (
    INTRO_SPEECH, SCENARIO_ID, SCENES,
)


def test_narrated_defaults_match_direct_launch_and_validated_lab_plan():
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.plans import RunPlan
    from application_test_lab.playback_policy import playback_routes

    assert sum(item.scenario_id == SCENARIO_ID for item in DEMONSTRATIONS) == 1
    direct = demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID]
    laboratory = RunPlan((SCENARIO_ID,)).validated().parameters[SCENARIO_ID]
    for parameters in (direct, laboratory):
        assert parameters["narration_enabled"] is True
        assert parameters["show_hints"] is False
        assert "profile_id" not in parameters
    assert playback_routes((SCENARIO_ID,))[0].mode == "isolated"

    explicit = demo_plan([SCENARIO_ID], {
        "narration_enabled": False, "show_hints": True,
    }).parameters[SCENARIO_ID]
    assert explicit["narration_enabled"] is False
    assert explicit["show_hints"] is True


def test_route_instantiates_real_execution_and_has_all_authored_speech(qapp, tmp_path):
    from application_test_lab.agent_skills_demo.execution import AgentSkillsDemoExecution
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.demonstration_speech import description_speech, russian_speech_text
    from application_test_lab.narration import normalized_text
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.registry import create_execution

    texts = set(source_texts((SCENARIO_ID,)).values())
    assert all(russian_speech_text(normalized_text(text)) in texts for text in (
        INTRO_SPEECH, *(description_speech(scene.speech_text) for scene in SCENES),
    ))
    assert all(scene.narration and scene.speech_text for scene in SCENES)
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path),
        parameters=demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID])
    assert isinstance(execution, AgentSkillsDemoExecution)
    assert not execution.timer.isActive()
    execution.deleteLater()
