"""Passive definitions for source-free, explicitly connected plugin checks."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from .contracts import ScenarioDefinition, ScenarioParameter

EXERCISE_ID = "plugins.conformance.exercise"
ABSENT_ID = "plugins.conformance.absent"
IDS = frozenset({EXERCISE_ID, ABSENT_ID})


def definitions():
    parameters = (
        ScenarioParameter("fixture_path", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Внешняя папка conformance-фикстуры"), "text", "", maximum=4096),
        ScenarioParameter("fixture_receipt_sha256", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "SHA-256 fixture-receipt.json"), "text", "", maximum=64),
        ScenarioParameter("required_kinds", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обязательные хосты через запятую"), "text", "application,mode,code,selector,capture,cv", maximum=512),
        ScenarioParameter("optional_kinds", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Дополнительные хосты через запятую"), "text", "learning,agent,runtime", maximum=512),
        ScenarioParameter("require_writable", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Требовать привязанные disposable-данные для записи"), "bool", False),
        ScenarioParameter("disable_after", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выключить фикстуру через окно расширений после проверки"), "bool", False),
        ScenarioParameter("disable_receipt", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Квитанция выключения для фазы отсутствия"), "text", "", maximum=4096),
        ScenarioParameter("disable_receipt_sha256", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "SHA-256 квитанции выключения"), "text", "", maximum=64),
        ScenarioParameter("step_delay_ms", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задержка шагов, мс"), "int", 80, minimum=20, maximum=1000),
        ScenarioParameter("screenshots", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
    )
    return (
        ScenarioDefinition(EXERCISE_ID, "GUI", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Расширения: публичные интерфейсы и данные"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет явно подключённую внешнюю фикстуру: реальные controls, доступные порты, preview/apply, отказы, восстановление и Code без отправки задач. Недоступные возможности сохраняются отдельно."),
            180, default_selected=False, mutates_workspace=True, parameters=parameters),
        ScenarioDefinition(ABSENT_ID, "GUI", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Расширения: отсутствие после отключения и перезапуска"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "В новом процессе проверяет отсутствие отключённой фикстуры в каталогах и настоящих хостах. Папка и исходники плагина сохраняются."),
            40, default_selected=False, mutates_workspace=False, parameters=parameters),
    )


__all__ = ["EXERCISE_ID", "ABSENT_ID", "IDS", "definitions"]
