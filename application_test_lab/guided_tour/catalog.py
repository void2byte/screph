"""Static opt-in catalog of the existing Test Lab."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ..contracts import ScenarioDefinition, ScenarioParameter as P
from ..demonstrations import DEMONSTRATIONS, PRESENTATION_PARAMETERS

GUIDED_TOUR_SCENARIOS = (ScenarioDefinition(
    'demo.guided-tour', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Демонстрации'),
    QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Учебный тур: изображение → проверяемый результат'),
    QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Настоящие Canvas/CV/save/Runtime, подписи, курсор и кадры. Отдельные главы используют выбранную модель.'),
    1100, default_selected=False, mutates_workspace=True, capability='element-selection',
    parameters=PRESENTATION_PARAMETERS + (
        P('ui_locale', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Язык интерфейса'), 'choice', 'ru_RU',
          choices=('ru_RU', 'en_US', 'zh_CN')),
        P('preset', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Монтаж'), 'choice', 'full',
          choices=('full', 'website', 'chapter', 'screenshots')),
        P('scope', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Покрытие'), 'choice', 'connected',
          choices=('connected', 'complete')),
        P('chapter', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Глава'), 'choice', 'all',
          choices=('all', 'orientation', 'sources', 'authoring', 'vision', 'learning', 'delivery',
                   'runtime', 'code', 'agent', 'voice', 'input', 'environment', 'conclusion',
                   'datasets', 'cv_methods', 'screen_capture_codex', 'screen_capture', 'video_import', 'cv_pipeline', 'processing_panel', 'canvas_project', 'project_code')),
        P('pause_between_steps', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Пауза после шага'), 'bool', False),
        P('pace', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Темп действий'), 'choice', 'natural',
          choices=('natural', 'slow')),
        P('seed', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Seed'), 'int', 73129, minimum=0, maximum=2147483647),
        P('script_runtime_path', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Готовый Python для учебного Code'), 'text', '', maximum=4096),
        P('saved_project_path', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Сохранённый пример Canvas (manifest.json)'), 'text', '', maximum=4096),
        P('code_response_mode', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Ответ Code: показ записи или подготовка'), 'choice', 'prepared', choices=('prepared', 'record')),
        P('code_recording_path', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Подготовленный ответ Code (пусто — встроенный)'), 'text', '', maximum=4096),
        P('video', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Непрерывная запись кадров'), 'bool', True),
        P('screenshots', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Чистые и аннотированные PNG'), 'bool', True),
        P('reduced_motion', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Уменьшить движение курсора'), 'bool', False),
        P('max_pause_seconds', QT_TRANSLATE_NOOP('ApplicationTestLabCatalog', 'Максимальная пауза, с'), 'int', 120,
          minimum=10, maximum=300),
    )),)

# Separate IDs allow one ordinary run plan to execute every story in order.
from dataclasses import replace
GUIDED_TOUR_SCENARIOS += tuple(
    replace(GUIDED_TOUR_SCENARIOS[0], scenario_id=demo.scenario_id,
            group=QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Демонстрации"),
            title=demo.title, description=demo.description,
            parameters=tuple(replace(p, default=demo.chapter) if p.name == "chapter"
                             else replace(p, default="chapter") if p.name == "preset" else p
                             for p in GUIDED_TOUR_SCENARIOS[0].parameters))
    for demo in DEMONSTRATIONS if demo.chapter and demo.chapter != "all"
)
