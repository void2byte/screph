from types import SimpleNamespace

from application_test_lab.catalog import scenario_catalog
from application_test_lab.registry import create_execution
from application_test_lab.journeys.base import LiveJourneyExecution
from application_test_lab.journeys.cv_graph_composition import SCENARIO_ID, composition_journey


def test_graph_composition_plan_uses_real_journey_and_has_only_local_parameters(qapp, tmp_path):
    definition = next(item for item in scenario_catalog() if item.scenario_id == SCENARIO_ID)
    assert not definition.default_selected
    assert definition.mutates_workspace
    assert {parameter.name for parameter in definition.parameters} == {"step_delay_ms", "screenshots"}
    values = {parameter.name: parameter.validate(parameter.default) for parameter in definition.parameters}
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path), parameters=values)
    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey is composition_journey and execution.prepare_scene and execution.manage_canvas
    execution.deleteLater()
