from types import SimpleNamespace

from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.journeys.registry import create
from application_test_lab.plans import RunPlan


def test_code_workspace_ux_is_a_registered_isolated_journey(tmp_path):
    plan = RunPlan(("code.workspace-ux",)).validated()
    assert plan.scenario_ids == ("code.workspace-ux",)

    execution = create(
        "code.workspace-ux",
        SimpleNamespace(workspace_root=tmp_path),
        {"step_delay_ms": 80, "screenshots": True},
        parent=None,
    )

    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey.__name__ == "code_workspace_ux"


def test_code_canvas_navigation_is_a_registered_isolated_journey(tmp_path):
    plan = RunPlan(("code.canvas-navigation",)).validated()
    assert plan.scenario_ids == ("code.canvas-navigation",)

    execution = create(
        "code.canvas-navigation",
        SimpleNamespace(workspace_root=tmp_path),
        {"step_delay_ms": 80, "screenshots": True},
        parent=None,
    )

    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey.__name__ == "code_canvas_navigation"
