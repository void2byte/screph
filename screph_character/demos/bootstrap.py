"""Register the optional finite character scenario in this demonstration process."""
from pathlib import Path

DEMO_ROOT = Path(__file__).resolve().parent
PROJECT = DEMO_ROOT.parent.parent
SCENARIO_ID = "experimental.drag-drop-robot"
SHOWCASE_ID = "demo.applied-coins"


def install():
    from PySide6.QtCore import QT_TRANSLATE_NOOP
    from application_test_lab import catalog, registry
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter

    if any(item.scenario_id == SCENARIO_ID for item in catalog.SCENARIOS):
        return
    catalog.SCENARIOS += (ScenarioDefinition(
        SCENARIO_ID, "Эксперименты", "Drag and Drop Robot",
        "Робот показывает настройки трея и диагностики в настоящем окне Screph.",
        60, default_selected=False, parameters=(ScenarioParameter(
            "profile_logging_navigation", QT_TRANSLATE_NOOP(
                "ApplicationTestLabCatalog", "Диагностика перехода к логированию"),
            "bool", False),)),)
    # Only this optional character process decorates the existing coins route.
    # Its identity, narration inventory and shared scene contracts stay intact.
    original = registry.create_execution

    def create_execution(scenario_id, context, *, parameters=None, parent=None):
        if scenario_id == SHOWCASE_ID and (parameters or {}).get("character_enabled", True):
            from screph_character.demos.coins_showcase import CharacterCoinsExecution
            return CharacterCoinsExecution(context, parent=parent, parameters=parameters)
        if scenario_id == SCENARIO_ID:
            from screph_character.demos.robot_scenario import RobotDemoExecution
            return RobotDemoExecution(context, parent, parameters=parameters)
        return original(scenario_id, context, parameters=parameters, parent=parent)

    registry.create_execution = create_execution

