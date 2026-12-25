"""Opt-in plugin authoring film on the existing managed Test Lab lifecycle."""

WORKFLOW_ID = "experimental.plugin-authoring-workflow"
FILM_ID = "experimental.plugin-authoring-film"
IDS = frozenset({WORKFLOW_ID, FILM_ID})


def definitions():
    import os
    if os.environ.get("SCREPH_PLUGIN_FILM_EXPERIMENTS") != "1":
        return ()
    return tuple(definition(identity) for identity in (WORKFLOW_ID, FILM_ID))


def definition(identity):
    from PySide6.QtCore import QCoreApplication as T
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    if identity not in IDS:
        raise ValueError("Unknown plugin film scenario")
    def label(value):
        return T.translate("ApplicationTestLabCatalog", value)
    text_fields = (
        ("plugin_path", "Личная папка расширения", 4096),
        ("plugin_id", "Идентификатор расширения", 128),
        ("context_id", "Предметный контекст", 128),
        ("connection_receipt", "Квитанция подключения", 4096),
        ("connection_receipt_sha256", "SHA-256 квитанции подключения", 64),
        ("baseline_receipt", "Результат первой проверки", 4096),
        ("baseline_receipt_sha256", "SHA-256 первой проверки", 64),
        ("narration_asset_root", "Подготовленная озвучка", 4096),
        ("source_report", "Исходная запись авторства для монтажных сцен", 4096),
        ("agent_recording", "Записанный ответ Агента", 4096),
        ("agent_recording_sha256", "SHA-256 записанного ответа", 64),
    )
    film = identity == FILM_ID
    return ScenarioDefinition(identity, "External", label(
        "Фильм: создаём расширение" if film else "Расширение: функциональный маршрут фильма"),
        label("Авторство встроенным Агентом, подключение после перезапуска и проверка обработки изображения."),
        1800, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            P("phase", label("Фаза маршрута"), "choice", "author", choices=("author", "refine", "verify", "pickup") if film else ("author", "refine", "verify")),
            *(P(name, label(title), "text", "", maximum=limit) for name, title, limit in text_fields),
            P("presentation", label("Показ с озвучкой и указателем"), "bool", film),
            P("narration_enabled", label("Озвучка"), "bool", film),
            P("narration_locale", label("Язык фильма"), "choice", "ru-RU", choices=("ru-RU", "en-US", "zh-CN")),
            P("show_hints", label("Показывать полный текст"), "bool", False),
            P("record_video", label("Запись видео"), "bool", film),
            P("video_fps", label("Кадров в секунду"), "choice", "12", choices=("12", "24", "30")),
            P("speed_percent", label("Темп указателя, %"), "int", 100, minimum=25, maximum=200),
            P("reduced_motion", label("Уменьшить движение"), "bool", False),
            P("screenshots", label("Сохранять снимки"), "bool", True),
            P("debug_capture_actions", label("Снимки после действий"), "bool", film),
            P("step_delay_ms", label("Интервал шага, мс"), "int", 25, minimum=10, maximum=1000),
        ))


def create(context, parameters=None, parent=None, *, scenario_id):
    from .execution import PluginFilmExecution
    values = {item.name: item.default for item in definition(scenario_id).parameters}
    values.update(parameters or {})
    if scenario_id == WORKFLOW_ID and any(values[name] for name in ("presentation", "record_video", "narration_enabled")):
        raise ValueError("Functional qualification has no presentation, recording or narration")
    if scenario_id == FILM_ID and not values["presentation"]:
        raise ValueError("Use the functional route for qualification without presentation")
    return PluginFilmExecution(context, scenario_id=scenario_id, parameters=values, parent=parent)
