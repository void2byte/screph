"""Opt-in execution of a source-reviewed authentic Agent recording."""

SCENARIO_ID = "experimental.intro-film-agent-code"


def definition():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    from application_test_lab.demonstrations import PRESENTATION_PARAMETERS
    from ..narration_assets import parameter
    from ..story import parameter as story_parameter
    return ScenarioDefinition(SCENARIO_ID, "External", QCoreApplication.translate("ApplicationTestLabCatalog", "Вводный фильм: выполнить код записи"),
        QCoreApplication.translate("ApplicationTestLabCatalog", "Просмотр точного исходника в Monaco, Final Code, проверка CSV и contact sheet."),
        480, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=PRESENTATION_PARAMETERS + (
            parameter(),
            story_parameter(),
            P("recording_directory", QCoreApplication.translate("ApplicationTestLabCatalog", "Каталог настоящей записи кода"), "text", "", maximum=4096),
            P("reviewed_source_sha256", QCoreApplication.translate("ApplicationTestLabCatalog", "SHA-256 просмотренного исходника"), "text", "", maximum=64),
            P("native_run_report", QCoreApplication.translate("ApplicationTestLabCatalog", "Отчёт пройденного запуска деталей"), "text", "", maximum=4096),
            P("revalidate_project", "Revalidate recorded code on a freshly verified equivalent project", "bool", False),
            P("step_delay_ms", QCoreApplication.translate("ApplicationTestLabCatalog", "Пауза между действиями, мс"), "int", 80, minimum=10, maximum=2000),
            P("screenshots", QCoreApplication.translate("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
            P("record_video", QCoreApplication.translate("ApplicationTestLabCatalog", "Записывать видео"), "bool", False),
            P("reduced_motion", QCoreApplication.translate("ApplicationTestLabCatalog", "Уменьшить движение курсора"), "bool", False),
        ))


def create(context, parameters, parent=None):
    from .execution import FilmAgentCodeExecution
    defaults = {item.name: item.default for item in definition().parameters}
    defaults.update(parameters)
    from ..narration_assets import attach
    return attach(FilmAgentCodeExecution(context, parameters=defaults, parent=parent))
