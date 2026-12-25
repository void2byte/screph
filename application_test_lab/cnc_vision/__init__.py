"""Opt-in CNC module qualification and historical prototype workflows."""
import os

SCENARIO_ID = "experimental.cnc-vision-authoring"
VERIFY_ID = "experimental.cnc-vision-verification"
DEMO_ID = "experimental.cnc-vision-demonstration"
CAMERA_VERIFY_ID = "experimental.camera-calibration-verification"
CAMERA_DEMO_ID = "experimental.camera-calibration-demonstration"
MODULE_VERIFY_ID = "experimental.cnc-runtime-module"
MODULE_DEMO_ID = "experimental.cnc-runtime-demonstration"


def definitions():
    if os.environ.get("SCREPH_CNC_VISION_EXPERIMENTS") != "1":
        return ()
    from PySide6.QtCore import QCoreApplication as T
    from application_test_lab.contracts import ScenarioDefinition, ScenarioParameter as P
    result = (ScenarioDefinition(SCENARIO_ID, "External",
        T.translate("ApplicationTestLabCatalog", "ЧПУ: живое создание программы агентом"),
        T.translate("ApplicationTestLabCatalog", "Настоящий запрос Screph Code, сохранение ответа и проверка созданной программы."),
        1800, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            P("step_delay_ms", T.translate("ApplicationTestLabCatalog", "Период проверки готовности"), "int", 50, minimum=10, maximum=2000),
            P("screenshots", T.translate("ApplicationTestLabCatalog", "Снимки результата"), "bool", True),
            P("workspace", T.translate("ApplicationTestLabCatalog", "Рабочая папка продолжения"), "text", "", maximum=4096),
            P("followup", T.translate("ApplicationTestLabCatalog", "Дополнительное задание"), "text", "", maximum=20000),
            P("host_integration", T.translate("ApplicationTestLabCatalog", "Авторство интеграции Industrial в Screph"), "bool", False),
            P("managed_code", T.translate("ApplicationTestLabCatalog", "Управляемый сеанс Code внутри Screph"), "bool", False),
        )), ScenarioDefinition(VERIFY_ID, "External",
        T.translate("ApplicationTestLabCatalog", "ЧПУ: исполнение созданной программы"),
        T.translate("ApplicationTestLabCatalog", "Запуск сохранённого кода в окне «Запуск и проверка» и проверка результатов."),
        180, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            P("step_delay_ms", T.translate("ApplicationTestLabCatalog", "Период проверки готовности"), "int", 50, minimum=10, maximum=2000),
            P("screenshots", T.translate("ApplicationTestLabCatalog", "Снимки результата"), "bool", True),
            P("workspace", T.translate("ApplicationTestLabCatalog", "Рабочая папка программы"), "text", "", maximum=4096),
            P("recording", T.translate("ApplicationTestLabCatalog", "Запись авторства"), "text", "", maximum=4096),
            P("host_recording", T.translate("ApplicationTestLabCatalog", "Запись авторства интеграции Industrial"), "text", "", maximum=4096),
            P("processing_image", T.translate("ApplicationTestLabCatalog", "Изображение для обработки Screph"), "text", "", maximum=4096),
            P("automatic_cycle", T.translate("ApplicationTestLabCatalog", "Автоматическая подготовка и применение"), "bool", False),
            P("batch_cycle", T.translate("ApplicationTestLabCatalog", "Партия заготовок под разными углами"), "bool", False),
            P("industrial_runtime", T.translate("ApplicationTestLabCatalog", "Запуск промышленной программы из Screph"), "bool", False),
            P("calibration_only", T.translate("ApplicationTestLabCatalog", "Глава калибровки камеры Screph"), "bool", False),
            P("table_only", T.translate("ApplicationTestLabCatalog", "Привязка стола по известным размерам"), "bool", False),
        )))
    demonstration = ScenarioDefinition(DEMO_ID, "External",
        T.translate("ApplicationTestLabCatalog", "ЧПУ: запись проверенной демонстрации"),
        T.translate("ApplicationTestLabCatalog", "Проверенная цепочка Screph и созданной агентом программы с сохранённым ответом и озвучкой."),
        600, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=result[1].parameters + (
            P("focus_screph", T.translate("ApplicationTestLabCatalog", "Проверить фрагмент подключения Screph"), "bool", False),
            P("verified_report", T.translate("ApplicationTestLabCatalog", "Успешный функциональный отчёт"), "text", "", maximum=4096),
            P("record_video", T.translate("ApplicationTestLabCatalog", "Записывать видео"), "bool", True),
            P("narration_asset_root", T.translate("ApplicationTestLabCatalog", "Подготовленная озвучка"), "text", "", maximum=4096),
            P("narration_enabled", T.translate("ApplicationTestLabCatalog", "Озвучка"), "bool", True),
            P("narration_locale", T.translate("ApplicationTestLabCatalog", "Язык озвучки"), "choice", "auto", choices=('auto','ru-RU','en-US','zh-CN')),
            P("reduced_motion", T.translate("ApplicationTestLabCatalog", "Сокращённая анимация"), "bool", False),
            P("show_hints", T.translate("ApplicationTestLabCatalog", "Текстовые подсказки"), "bool", False),
        ))
    camera_parameters = tuple(p for p in result[1].parameters if p.name in {"step_delay_ms", "screenshots"}) + (
        P('ui_locale', T.translate('ApplicationTestLabCatalog', 'Язык интерфейса'), 'choice', 'ru-RU', choices=('ru-RU','en-US','zh-CN')),)
    camera_demo_parameters = camera_parameters + tuple(p for p in demonstration.parameters if p.name in {
        "verified_report", "record_video", "narration_asset_root", "narration_enabled", "narration_locale", "reduced_motion", "show_hints"})
    table_parameter = tuple(p for p in result[1].parameters if p.name == "table_only")
    return result + (demonstration,
        ScenarioDefinition(MODULE_VERIFY_ID, "External",
            T.translate("ApplicationTestLabCatalog", "Компьютерное зрение → CNC Runtime: проверка процесса"),
            T.translate("ApplicationTestLabCatalog", "Подрежим, настройка обработки изображения, исполнение схем и применение результата без обращения к агенту."),
            600, default_selected=False, mutates_workspace=True, capability="element-selection", parameters=camera_parameters),
        ScenarioDefinition(MODULE_DEMO_ID, "External",
            T.translate("ApplicationTestLabCatalog", "CNC Runtime: автоматический рабочий процесс"),
            T.translate("ApplicationTestLabCatalog", "Настройка компьютерного зрения в Screph и результат в исполняющей программе CNC Runtime."),
            600, default_selected=False, mutates_workspace=True, capability="element-selection", parameters=camera_demo_parameters + (
                P('integration_only', T.translate('ApplicationTestLabCatalog', 'Только глава подрежима и запуска'), 'bool', False),)),
        ScenarioDefinition(CAMERA_VERIFY_ID, "External",
            T.translate("ApplicationTestLabCatalog", "Калибровка камеры: функциональная проверка"),
            T.translate("ApplicationTestLabCatalog", "Мишень, оптика, независимые контрольные кадры и сохранение профиля."),
            300, default_selected=False, mutates_workspace=True, capability="element-selection", parameters=camera_parameters + table_parameter),
        ScenarioDefinition(CAMERA_DEMO_ID, "External",
            T.translate("ApplicationTestLabCatalog", "Калибровка камеры: учебная демонстрация"),
            T.translate("ApplicationTestLabCatalog", "Общая калибровка камеры на нейтральной мишени."),
            600, default_selected=False, mutates_workspace=True, capability="element-selection", parameters=camera_demo_parameters + table_parameter))


def create(context, parameters, parent=None, *, scenario_id=SCENARIO_ID):
    from .execution import CNCExecution
    definition = next(d for d in definitions() if d.scenario_id == scenario_id)
    defaults = {p.name: p.default for p in definition.parameters}
    defaults.update(parameters or {})
    if scenario_id in (MODULE_VERIFY_ID, MODULE_DEMO_ID):
        defaults['module_cycle'] = True
        if defaults.get('integration_only'):
            from .module_workflow import workflow
        else:
            from .vision_workflow import workflow
        journey = workflow
    elif scenario_id in (CAMERA_VERIFY_ID, CAMERA_DEMO_ID):
        defaults["calibration_only"] = True
        from .verification import verify_camera
        journey = verify_camera
    elif scenario_id in (VERIFY_ID, DEMO_ID):
        from .verification import verify
        journey = verify
    else:
        from .authoring import authoring
        journey = authoring
    return CNCExecution(context, scenario_id=scenario_id,
        parameters=defaults, journey=journey, parent=parent, prepare=False)
