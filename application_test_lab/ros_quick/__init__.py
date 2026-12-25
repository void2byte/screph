"""Separate, opt-in direct ROS package workflow; the original film is untouched."""
import os

FUNCTIONAL_ID = "experimental.ros-quick-workflow"
DEMO_ID = "experimental.ros-quick-demo"


def definitions():
    if os.environ.get("SCREPH_ROS_FILM_EXPERIMENTS") != "1":
        return ()
    from PySide6.QtCore import QCoreApplication as T
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    from application_test_lab.demonstrations import PRESENTATION_PARAMETERS
    shared = (
        P("input_paths_file", T.translate("ApplicationTestLabCatalog", "Фотографии деталей"), "text", "", maximum=4096),
        P("step_delay_ms", T.translate("ApplicationTestLabCatalog", "Период проверки готовности"), "int", 10, minimum=10, maximum=2000),
        P("screenshots", T.translate("ApplicationTestLabCatalog", "Снимки результата"), "bool", True),
        P("record_video", T.translate("ApplicationTestLabCatalog", "Запись видео"), "bool", False),
        P("reduced_motion", T.translate("ApplicationTestLabCatalog", "Уменьшить движение"), "bool", False),
        P("narration_asset_root", T.translate("ApplicationTestLabCatalog", "Каталог озвучки"), "text", "", maximum=4096),
    )
    return tuple(ScenarioDefinition(key, "External",
        T.translate("ApplicationTestLabCatalog", title),
        T.translate("ApplicationTestLabCatalog", "Папка в Capture → рамка → Contours → обычное сохранение ROS 2, без Code и установленной ROS."),
        240, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(PRESENTATION_PARAMETERS if key == DEMO_ID else ()) + shared)
        for key, title in ((FUNCTIONAL_ID, "ROS: быстрый функциональный экспорт"),
                           (DEMO_ID, "ROS: быстрый путь от фотографий к пакету")))


def create(context, parameters, parent=None, *, scenario_id):
    definition = next(row for row in definitions() if row.scenario_id == scenario_id)
    values = {p.name: p.default for p in definition.parameters}
    values.update(parameters or {})
    from .execution import QuickRosExecution
    return QuickRosExecution(context, scenario_id=scenario_id, parameters=values, parent=parent)
