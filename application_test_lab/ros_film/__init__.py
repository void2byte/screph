"""Opt-in ROS narrative, executed by the ordinary managed Test Lab."""

SCENARIO_ID = "experimental.ros-film"
AUTHORING_ID = "experimental.ros-film-autotune-authoring"
REPLAY_ID = "experimental.ros-film-autotune-replay"


def experimental_definitions():
    import os
    if os.environ.get("SCREPH_ROS_FILM_EXPERIMENTS") != "1":
        return ()
    from .workflow import definition as workflow_definition
    return (definition(), auto_tune_definition(AUTHORING_ID), auto_tune_definition(REPLAY_ID),
            workflow_definition())


def auto_tune_definition(scenario_id):
    from dataclasses import replace
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioParameter as P
    return replace(definition(), scenario_id=scenario_id,
        title=QCoreApplication.translate("ApplicationTestLabCatalog", "ROS-фильм: записанный подбор операции VLM"),
        description=QCoreApplication.translate("ApplicationTestLabCatalog", "Точный ответ VLM проходит штатный разбор и меняет обработку в интерфейсе."),
        parameters=tuple(p for p in definition().parameters if p.name not in {"ros_python", "domain_id"}) + (
            P("auto_tune_recover_capture", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверить применение ранее записанного ответа"), "bool", False),
            P("auto_tune_resume_prefix_directory", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверенная начальная часть записи для продолжения"), "text", "", maximum=4096),
            P("auto_tune_background_navigation", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверить смену рамки во время подбора CV"), "bool", False),
            P("auto_tune_prepare_only", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверить подготовку чата без обращения к модели"), "bool", False),
        ))


def create_auto_tune(context, parameters, parent=None, *, scenario_id):
    from .auto_tune_authoring import AutoTuneAuthoringExecution
    values = {item.name: item.default for item in auto_tune_definition(scenario_id).parameters}
    values.update(parameters)
    return AutoTuneAuthoringExecution(context, scenario_id=scenario_id, parameters=values, parent=parent)


def definition():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    from application_test_lab.demonstrations import PRESENTATION_PARAMETERS
    return ScenarioDefinition(SCENARIO_ID, "External", QCoreApplication.translate("ApplicationTestLabCatalog", "Фильм: от контура детали к коду для ROS"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "Настройка CV в Screph, просмотр полученного кода и его исполнение в отдельном ROS-узле."),
        600, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=PRESENTATION_PARAMETERS + (
            P("screenplay_profile", QCoreApplication.translate("ApplicationTestLabCatalog", "Редакция рассказа"), "choice", "current",
              choices=("current", "nyla-3.2")),
            P("ros_python", QCoreApplication.translate("ApplicationTestLabCatalog", "Python готовой среды ROS"), "text", "", maximum=4096),
            P("input_paths_file", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверенные фотографии деталей"), "text", "", maximum=4096),
            P("narration_asset_root", QCoreApplication.translate("ApplicationTestLabCatalog", "Подготовленная озвучка фильма"), "text", "", maximum=4096),
            P("auto_tune_recording_directory", QCoreApplication.translate("ApplicationTestLabCatalog", "Запись диалога агента"), "text", "", maximum=4096),
            P("auto_tune_manifest_sha256", QCoreApplication.translate("ApplicationTestLabCatalog", "SHA256 записи для воспроизведения"), "text", "", maximum=64),
            P("domain_id", QCoreApplication.translate("ApplicationTestLabCatalog", "Домен учебного обмена ROS"), "int", 178, minimum=0, maximum=232),
            P("step_delay_ms", QCoreApplication.translate("ApplicationTestLabCatalog", "Пауза действий, мс"), "int", 25, minimum=10, maximum=2000),
            P("screenshots", QCoreApplication.translate("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
            P("record_video", QCoreApplication.translate("ApplicationTestLabCatalog", "Записывать фильм"), "bool", False),
            P("reduced_motion", QCoreApplication.translate("ApplicationTestLabCatalog", "Уменьшить движение курсора"), "bool", False),
        ))


def create(context, parameters, parent=None):
    from .execution import RosFilmExecution
    from .story import attach_narration
    values = {item.name: item.default for item in definition().parameters}
    values.update(parameters)
    return attach_narration(RosFilmExecution(context, parameters=values, parent=parent))
