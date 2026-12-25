"""The whole-program qualification stays opt-in and uses the shared lifecycle."""

from types import SimpleNamespace

from application_test_lab.catalog import scenario_catalog
from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.plans import RunPlan
from application_test_lab.registry import create_execution


def test_program_mode_projection_is_bounded_opt_in_without_model_jobs(qtbot, tmp_path):
    definition = next(item for item in scenario_catalog()
                      if item.scenario_id == "app.program-mode.projection")
    assert not definition.default_selected
    assert definition.mutates_workspace
    assert definition.estimated_seconds <= 60
    plan = RunPlan((definition.scenario_id,)).validated()
    execution = create_execution(definition.scenario_id,
                                 SimpleNamespace(workspace_root=tmp_path),
                                 parameters=plan.parameters[definition.scenario_id])
    assert isinstance(execution, LiveJourneyExecution)
    assert not execution.manage_canvas and not execution.prepare_scene
    assert execution.scenario_id == definition.scenario_id
    execution.deleteLater()
    extended = RunPlan((definition.scenario_id,), parameters={
        definition.scenario_id: {"inspect_surfaces": True},
    }).validated()
    assert extended.parameters[definition.scenario_id]["inspect_surfaces"] is True
