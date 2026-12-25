"""Finite opt-in authoring and offline playback; outside DEMONSTRATIONS."""
AUTHORING_ID = "experimental.intro-film-agent-authoring"
REPLAY_ID = "experimental.intro-film-agent-replay"


def definition(*, authoring):
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    from application_test_lab.demonstrations import PRESENTATION_PARAMETERS
    from ..narration_assets import parameter
    from ..story import parameter as story_parameter
    common = (P("scene_id", QCoreApplication.translate("ApplicationTestLabCatalog", "Сцена фильма"), "choice", "13", choices=("13", "14", "16")),
        P("step_delay_ms", QCoreApplication.translate("ApplicationTestLabCatalog", "Пауза между действиями, мс"), "int", 80, minimum=10, maximum=2000),
        P("screenshots", QCoreApplication.translate("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
        P("reduced_motion", QCoreApplication.translate("ApplicationTestLabCatalog", "Уменьшить движение курсора"), "bool", False))
    specific = ((P("native_run_report", QCoreApplication.translate("ApplicationTestLabCatalog", "Отчёт пройденного запуска деталей"), "text", "", maximum=4096),
        P("backend", QCoreApplication.translate("ApplicationTestLabCatalog", "Агентная среда"), "choice", "codex", choices=("codex",)),
        P("profile_id", QCoreApplication.translate("ApplicationTestLabCatalog", "Назначенная роль LLM"), "text", "", maximum=120)) if authoring else
        (P("recording_directory", QCoreApplication.translate("ApplicationTestLabCatalog", "Каталог опубликованной записи"), "text", "", maximum=4096),
         P("include_learning_story", QCoreApplication.translate("ApplicationTestLabCatalog", "Показать правку, датасет и обучение"), "bool", False),
         P("record_video", QCoreApplication.translate("ApplicationTestLabCatalog", "Записывать видео"), "bool", False)))
    return ScenarioDefinition(AUTHORING_ID if authoring else REPLAY_ID, "External",
        (QCoreApplication.translate("ApplicationTestLabCatalog", "Вводный фильм: записать настоящий ответ") if authoring else QCoreApplication.translate("ApplicationTestLabCatalog", "Вводный фильм: показать запись")),
        (QCoreApplication.translate("ApplicationTestLabCatalog", "Один запрос выбранному агенту") if authoring else QCoreApplication.translate("ApplicationTestLabCatalog", "Проверенный ответ без сетевого запроса")),
        2100 if authoring else 120, default_selected=False, mutates_workspace=True,
        capability="element-selection", parameters=PRESENTATION_PARAMETERS + (parameter(), story_parameter()) + common + specific)


def authoring_definition():
    return definition(authoring=True)


def replay_definition():
    return definition(authoring=False)


def create_authoring(context, parameters, parent=None):
    from .authoring import FilmRecordingAuthoringExecution
    defaults = {item.name: item.default for item in authoring_definition().parameters}
    defaults.update(parameters)
    return FilmRecordingAuthoringExecution(context, parameters=defaults, parent=parent)


def create_replay(context, parameters, parent=None):
    from .playback import FilmRecordingReplayExecution
    defaults = {item.name: item.default for item in replay_definition().parameters}
    defaults.update(parameters)
    from ..narration_assets import attach
    return attach(FilmRecordingReplayExecution(context, parameters=defaults, parent=parent))
