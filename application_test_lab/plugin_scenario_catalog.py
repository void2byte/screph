"""Passive catalog for explicit trusted-local-plugin GUI qualification."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from .contracts import ScenarioDefinition, ScenarioParameter

CONNECT_ID = "plugins.personal.connect"
MOUNT_ID = "plugins.personal.mount"
IDS = frozenset({CONNECT_ID, MOUNT_ID})


def _text(name, title, maximum=4096):
    return ScenarioParameter(name, title, "text", "", maximum=maximum)


def definitions():
    common = (
        _text("plugin_path", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Папка или манифест доверенного личного плагина")),
        _text("plugin_id", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Идентификатор плагина"), 128),
        ScenarioParameter("step_delay_ms", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задержка шагов, мс"), "int", 80, minimum=20, maximum=1000),
        ScenarioParameter("screenshots", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
    )
    return (
        ScenarioDefinition(CONNECT_ID, "GUI",
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Личный плагин: подключение через Расширения"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбирает доверенную внешнюю папку в настоящем менеджере, подтверждает подключение и сохраняет хешированный результат для проверки после перезапуска. Python плагина в этой фазе не загружается."),
            40, default_selected=False, mutates_workspace=True, parameters=common),
        ScenarioDefinition(MOUNT_ID, "GUI",
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Личный плагин: интерфейс после перезапуска"),
            QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет ранее подключённый плагин в новом процессе, его интерфейс, ограничения CV и их восстановление; сохраняет снимки Selector и Code. Вызов модели и действия во внешних приложениях не выполняются."),
            70, default_selected=False, mutates_workspace=True, parameters=common + (
                _text("connection_receipt", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Результат фазы подключения")),
                _text("connection_receipt_sha256", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "SHA-256 результата подключения"), 64),
                ScenarioParameter("engine_mode", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Режим Selector"), "choice", "gui_automation",
                                  choices=("general", "gui_automation", "industrial", "uav", "ground_robotics")),
                _text("context_id", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекст Selector, если объявлен"), 128),
                _text("selector_widgets", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Имена виджетов Selector через запятую")),
                _text("code_widgets", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Имена виджетов Code через запятую")),
                _text("application_widgets", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Имена виджетов окна расширений через запятую")),
                _text("code_stage_button", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кнопка плагина для добавления черновика Code"), 128),
                _text("counter_button", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кнопка счётчика в окне расширений"), 128),
                _text("counter_label", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Метка счётчика в окне расширений"), 128),
                ScenarioParameter("counter_expected", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Начальное значение и значения после каждого нажатия через запятую"), "text", "0,1,2", maximum=1024),
            )),
    )
