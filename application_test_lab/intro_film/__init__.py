"""Opt-in experimental introductory-film routes; no public demo registration."""

SCENARIO_ID = "experimental.intro-film-parts"


def experimental_definitions():
    """Keep film work out of ordinary application and Lab menus."""
    import os

    if os.environ.get("SCREPH_INTRO_FILM_EXPERIMENTS") != "1":
        return ()
    from .agent_code import definition as agent_code_definition
    from .agent_recordings import authoring_definition, replay_definition
    from .language import definition as language_definition

    return (definition(), authoring_definition(), replay_definition(), agent_code_definition(), language_definition())


def definition():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    from application_test_lab.demonstrations import PRESENTATION_PARAMETERS
    from .narration_assets import parameter
    from .story import parameter as story_parameter
    return ScenarioDefinition(SCENARIO_ID, "External", QCoreApplication.translate("ApplicationTestLabCatalog", "Вводный фильм: детали"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "Импорт списка файлов, область Canvas, сохранённая обработка и пакетный запуск."),
        240, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=PRESENTATION_PARAMETERS + (
            parameter(),
            story_parameter(),
            P("input_paths_file", QCoreApplication.translate("ApplicationTestLabCatalog", "JSON со списком исходных файлов"), "text", "", maximum=4096),
            P("cv_recording_directory", QCoreApplication.translate("ApplicationTestLabCatalog", "Сохранённый совет агента об обработке"), "text", "", maximum=4096),
            P("include_batch", QCoreApplication.translate("ApplicationTestLabCatalog", "Проверить пакетную обработку отдельной программой"), "bool", True),
            P("include_preparation", QCoreApplication.translate("ApplicationTestLabCatalog", "Показать освещение и сегментацию"), "bool", False),
            P("article_media_only", QCoreApplication.translate("ApplicationTestLabCatalog", "Снять иллюстрации обработки и Code"), "bool", False),
            P("step_delay_ms", QCoreApplication.translate("ApplicationTestLabCatalog", "Пауза между действиями, мс"), "int", 80, minimum=10, maximum=2000),
            P("screenshots", QCoreApplication.translate("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
            P("record_video", QCoreApplication.translate("ApplicationTestLabCatalog", "Записывать видео"), "bool", False),
            P("reduced_motion", QCoreApplication.translate("ApplicationTestLabCatalog", "Уменьшить движение курсора"), "bool", False),
        ))


def create(context, parameters, parent=None):
    from .execution import IntroFilmPartsExecution
    defaults = {item.name: item.default for item in definition().parameters}
    defaults.update(parameters)
    from .narration_assets import attach
    return attach(IntroFilmPartsExecution(context, parameters=defaults, parent=parent))
