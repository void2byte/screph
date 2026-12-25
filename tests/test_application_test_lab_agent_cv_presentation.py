"""Finite plan/factory checks; the receipt and screenshot assertions run live."""

from types import SimpleNamespace

from application_test_lab.catalog import scenario_catalog
from application_test_lab.plans import RunPlan, profile_scenarios
from application_test_lab.registry import create_execution


SCENARIO = "agent.cv-action-presentation"


def test_cv_receipt_scenario_is_opt_in_and_needs_no_model():
    definition = next(row for row in scenario_catalog() if row.scenario_id == SCENARIO)
    assert definition.group == "Reliability"
    assert definition.mutates_workspace
    assert not definition.default_selected
    assert SCENARIO in profile_scenarios("reliability")
    assert SCENARIO not in profile_scenarios("external")
    assert {field.name for field in definition.parameters} == {"step_delay_ms", "screenshots"}
    plan = RunPlan((SCENARIO,)).validated()
    assert plan.parameters[SCENARIO] == {"step_delay_ms": 80, "screenshots": True}
    assert RunPlan.from_document(plan.to_document()) == plan


def test_cv_receipt_finite_factory_does_not_open_application_or_dispatch_model(qtbot, tmp_path):
    from application_test_lab.journeys.base import LiveJourneyExecution
    from application_test_lab.journeys.agent_cv_presentation import agent_cv_presentation

    def unexpected_selector():
        raise AssertionError("Factory must not start a live application")

    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=unexpected_selector)
    parameters = RunPlan((SCENARIO,)).validated().parameters[SCENARIO]
    execution = create_execution(SCENARIO, context, parameters=parameters)
    try:
        assert isinstance(execution, LiveJourneyExecution)
        assert execution.scenario_id == SCENARIO
        assert execution.journey is agent_cv_presentation
        assert execution.prepare_scene and not execution.retain_project
        assert not execution.timer.isActive() and execution.flow is None
        assert not execution.output.exists()
    finally:
        execution.deleteLater()
