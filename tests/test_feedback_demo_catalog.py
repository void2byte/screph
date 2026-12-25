from types import SimpleNamespace


def test_feedback_demo_is_registered_with_exact_narration_and_safe_defaults():
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.feedback_demo.content import DESCRIPTIONS, INTRO, SCENARIO_ID
    from application_test_lab.narration import normalized_text, text_key
    from application_test_lab.narration_catalog import source_texts

    plan = demo_plan([SCENARIO_ID], {})
    values = plan.parameters[SCENARIO_ID]
    assert values["narration_enabled"] is True
    assert values["show_hints"] is False
    assert values["record_video"] is False
    assert values["reduced_motion"] is False
    assert sum(item.scenario_id == SCENARIO_ID for item in DEMONSTRATIONS) == 1
    assert DEMONSTRATIONS.index(next(item for item in DEMONSTRATIONS if item.scenario_id == SCENARIO_ID)) == 2
    assert sum(item.scenario_id == SCENARIO_ID for item in scenario_catalog()) == 1

    inventory = source_texts()
    for text in (INTRO, *(row[2] for row in DESCRIPTIONS)):
        assert inventory[text_key(text)] == normalized_text(text)


def test_feedback_demo_factory_uses_dedicated_execution(tmp_path):
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.feedback_demo.content import SCENARIO_ID
    from application_test_lab.feedback_demo.execution import FeedbackDemoExecution
    from application_test_lab.registry import create_execution

    parameters = demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID]
    execution = create_execution(
        SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path),
        parameters=parameters,
    )
    try:
        assert isinstance(execution, FeedbackDemoExecution)
        assert not execution.timer.isActive()
    finally:
        execution.deleteLater()
