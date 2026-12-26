"""Named demonstrations share the ordinary validated Test Lab run plan."""
from dataclasses import dataclass
from PySide6.QtCore import QT_TRANSLATE_NOOP
from .contracts import ScenarioParameter as P
from .demonstration_preferences import CHARACTER_ENABLED_DEFAULT, JOKES_ENABLED_DEFAULT
from .applied_cv_demo.content import DEMONSTRATIONS as APPLIED_CV_DEMONSTRATIONS
from .applied_learning_demo.content import TITLE as LEARNING_TITLE, DESCRIPTION as LEARNING_DESCRIPTION, INTRO_SPEECH as LEARNING_SPEECH
from .applied_code_demo.content import TITLE as APPLIED_CODE_TITLE, DESCRIPTION as APPLIED_CODE_DESCRIPTION, INTRO_SPEECH as APPLIED_CODE_SPEECH
from .applied_capture_demo.content import TITLE as APPLIED_CAPTURE_TITLE, DESCRIPTION as APPLIED_CAPTURE_DESCRIPTION, INTRO_SPEECH as APPLIED_CAPTURE_SPEECH
from .applied_workspace_demo.content import TITLE as APPLIED_WORKSPACE_TITLE, DESCRIPTION as APPLIED_WORKSPACE_DESCRIPTION, INTRO_SPEECH as APPLIED_WORKSPACE_SPEECH
from .guided_tour.processing_panel_story import (
    SCENARIO_ID as PROCESSING_ID, TITLE as PROCESSING_TITLE,
    INTRO as PROCESSING_INTRO, SPEECH as PROCESSING_SPEECH,
)
from .lighting_demo.content import SCENARIO_ID as LIGHTING_ID, TITLE as LIGHTING_TITLE, INTRO as LIGHTING_INTRO, INTRO_SPEECH as LIGHTING_SPEECH
from .cv_graph_demo.content import SCENARIO_ID as GRAPH_ID, TITLE as GRAPH_TITLE, INTRO as GRAPH_INTRO, INTRO_SPEECH as GRAPH_SPEECH
from .canvas_map_demo.content import SCENARIO_ID as MAP_ID, TITLE as MAP_TITLE, INTRO as MAP_INTRO, INTRO_SPEECH as MAP_SPEECH
from .sequence_scene_demo.content import SCENARIO_ID as SCENE_ID, TITLE as SCENE_TITLE, INTRO as SCENE_INTRO, INTRO_SPEECH as SCENE_SPEECH
from .journeys.canvas_comparison_content import SCENARIO_ID, TITLE, INTRO
from .journeys.canvas_multiselect_content import (
    SCENARIO_ID as MULTISELECT_ID, TITLE as MULTISELECT_TITLE, INTRO as MULTISELECT_INTRO,
)
from .feedback_demo.content import SCENARIO_ID as FEEDBACK_ID, TITLE as FEEDBACK_TITLE, INTRO as FEEDBACK_INTRO
from .journeys.canvas_tool_tours_content import TOUR_IDS, INTRO as TOUR_INTRO, scenario_id as tool_tour_id
from .journeys.explorer_demo_content import SCENARIO_ID as EXPLORER_ID, TITLE as EXPLORER_TITLE, INTRO as EXPLORER_INTRO, INTRO_SPEECH as EXPLORER_SPEECH
from .agent_skills_demo.content import (
    SCENARIO_ID as SKILLS_ID, TITLE as SKILLS_TITLE,
    INTRO as SKILLS_INTRO, INTRO_SPEECH as SKILLS_SPEECH,
)
from .mcp_practice_demo.content import (
    SCENARIO_ID as MCP_PRACTICE_ID, TITLE as MCP_PRACTICE_TITLE,
    INTRO as MCP_PRACTICE_INTRO, INTRO_SPEECH as MCP_PRACTICE_SPEECH,
)


@dataclass(frozen=True)
class DemoDefinition:
    scenario_id: str
    title: str
    description: str
    chapter: str = ""
    speech_text: str = ""
    narration_enabled: bool = True
    show_hints: bool = False


# Learning order for new plans; existing RunPlan instances retain their sequence.
DEMONSTRATIONS = (
    DemoDefinition("demo.program-overview", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Знакомство со Screph"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На подготовленном проекте поиска детали разбираем путь от источника и разметки к обработке, датасету и программе. Отличаем описание задачи, предложение, сохранённый результат и его проверку.")),
    DemoDefinition("demo.setup-models-accounts", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Подключения, модели и голосовой ввод"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяем, что нужно именно вашей задаче: локальной обработке, OCR, нейросетям, агенту, коду или диктовке. Различаем аккаунт, подключение, назначение модели, среду и веса. Без установки и отправки пробных запросов.")),
    DemoDefinition(FEEDBACK_ID, FEEDBACK_TITLE, FEEDBACK_INTRO),
    DemoDefinition(SKILLS_ID, SKILLS_TITLE, SKILLS_INTRO, speech_text=SKILLS_SPEECH),
    DemoDefinition(MCP_PRACTICE_ID, MCP_PRACTICE_TITLE, MCP_PRACTICE_INTRO, speech_text=MCP_PRACTICE_SPEECH),
    DemoDefinition("demo.documentation-surfaces", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Окна и разделы Screph"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем главное окно и общие настройки, включаем упрощённый режим и возвращаем ручное управление. Затем рассматриваем учебный проект, историю Canvas и граф обработки.")),
    DemoDefinition("demo.canvas-project", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создание проекта на Canvas"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Описываем, что и где искать: область поиска, образец детали, признак и связь. Исправляем рамку, получаем маски, сохраняем и повторно открываем проект для продолжения в Screph Code."), "canvas_project"),
    DemoDefinition(MULTISELECT_ID, MULTISELECT_TITLE, MULTISELECT_INTRO),
    DemoDefinition(MAP_ID, MAP_TITLE, MAP_INTRO, speech_text=MAP_SPEECH),
    *(DemoDefinition(tool_tour_id(tour),
                     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", TOUR_INTRO[tour][0]),
                     QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", TOUR_INTRO[tour][1]))
      for tour in TOUR_IDS),
    DemoDefinition("demo.guided-tour", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "От изображения до результата"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создаём разметку и результаты обработки, добавляем учебный образец в датасет и сохраняем проект. Подготовленная программа проверяет деталь на исходном, смещённом и отрицательном кадрах. Это не генерация агентом и не обучение модели."), "all"),
    DemoDefinition("demo.video-import", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Видео: выбрать кадр события"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем видео прохода детали и выбираем кадр пересечения контрольной линии. Проверяем связь кадра Canvas с исходным видео; анализ и экспорт не подменяем просмотром."), "video_import"),
    DemoDefinition("demo.screen-capture", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запись окна: источник и частота"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбираем только учебное окно, исключаем курсор и получаем короткую последовательность с заданной частотой. Проверяем поступление новых кадров и остановку записи."), "screen_capture"),
    DemoDefinition("demo.screen-capture-codex", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кадры учебного окна: запись и просмотр"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Записываем движение фигуры в учебном окне: выбираем окно и частоту, наблюдаем поступление кадров и останавливаем захват. После остановки проверяем, что кадры доступны на таймлайне."), "screen_capture_codex"),
    DemoDefinition(SCENARIO_ID, TITLE, INTRO),
    DemoDefinition(PROCESSING_ID, PROCESSING_TITLE, PROCESSING_INTRO, "processing_panel",
                   speech_text=PROCESSING_SPEECH),
    DemoDefinition(LIGHTING_ID, LIGHTING_TITLE, LIGHTING_INTRO, speech_text=LIGHTING_SPEECH),
    DemoDefinition(GRAPH_ID, GRAPH_TITLE, GRAPH_INTRO, speech_text=GRAPH_SPEECH),
    DemoDefinition("demo.applied-capture", APPLIED_CAPTURE_TITLE, APPLIED_CAPTURE_DESCRIPTION, speech_text=APPLIED_CAPTURE_SPEECH),
    DemoDefinition(SCENE_ID, SCENE_TITLE, SCENE_INTRO, speech_text=SCENE_SPEECH),
    *(DemoDefinition(item.scenario_id, item.title, item.description,
                     speech_text=item.speech_text) for item in APPLIED_CV_DEMONSTRATIONS),
    DemoDefinition("demo.applied-learning", LEARNING_TITLE, LEARNING_DESCRIPTION, speech_text=LEARNING_SPEECH),
    DemoDefinition("demo.applied-code", APPLIED_CODE_TITLE, APPLIED_CODE_DESCRIPTION, speech_text=APPLIED_CODE_SPEECH),
    DemoDefinition("demo.applied-workspace", APPLIED_WORKSPACE_TITLE, APPLIED_WORKSPACE_DESCRIPTION, speech_text=APPLIED_WORKSPACE_SPEECH),
    DemoDefinition("demo.cv-methods", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Canny: чувствительность и актуальность маски"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Меняем один порог, пересчитываем маску и сравниваем сильные и слабые границы. Возвращаем значение и проверяем повторяемость на том же изображении."), "cv_methods"),
    DemoDefinition("demo.cv-practice-edges", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Практика обработки: контуры"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сравниваем пороги Canny на фотографии: видна ли полезная граница и сколько лишних деталей попало в маску. После показа параметры можно подобрать самостоятельно.")),
    DemoDefinition("demo.cv-practice-color", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Практика обработки: цветовая маска"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На фотографии с кофе сравниваем цветовую маску до и после повышения минимальной насыщенности. Проверяем сохранность нужного цвета и отсечение фона.")),
    DemoDefinition("demo.cv-practice-threshold", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Практика обработки: адаптивный порог"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "На изображении текста сравниваем размер окрестности и смещение C. Оцениваем читаемость деталей и помехи фона, а не количество белых пикселей само по себе.")),
    DemoDefinition("demo.cv-pipeline", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Чистый контур: Median Blur → Canny"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сравниваем Canny и схему Median Blur → Canny: помехи уменьшаются, граница детали сохраняется. Открываем цепочку и граф в отдельном окне, рассматриваем результаты шагов и возвращаемся к изображению. Используем готовый шаблон."), "cv_pipeline", speech_text="Сравним поиск границ до и после сглаживания. Затем раскроем цепочку и граф в отдельном окне, чтобы понять вклад операций и увидеть их связи. Это помогает настраивать сложные схемы, сохраняя возможность вернуться к изображению и проверить результат. Используем готовый шаблон."),
    DemoDefinition("demo.datasets", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Датасет классификации: импорт и проверка"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создаём четыре образца с двумя классами, пропускаем дубликат, находим неразмеченные изображения, подтверждаем и временно исключаем образцы. Без обучения и разметки рамок."), "datasets"),
    DemoDefinition("demo.cv-code-method", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Операция «Код Python»: от кода до маски"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задаём вход изображения и выходы маски и текста. Код проверяет порог красного канала и считает пиксели. Сохраняем операцию, разрешаем явный запуск и проверяем результат у области Canvas.")),
    DemoDefinition("demo.cv-ai-method", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Операция «Запрос к модели VLM» — чтение числа с изображения"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбираем модель общего назначения с поддержкой изображений, разрешаем отправку области и просим вернуть только четыре цифры. Сверяем ответ с изображением и сохранённым результатом.")),
    DemoDefinition("demo.project-code", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Screph Code: сохранённый проект и агент"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открываем рабочую копию проекта, правила агента, JSON и материалы обработки. Показываем заранее подготовленный ответ с названием модели и запускаем его точный исходник; результат проверяем на исходной детали, после перемещения и при отсутствии."), "project_code"),
    DemoDefinition("agent.annotation-demo.external", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент создаёт датасет"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Просим предложить классы людей и велосипедов и рамки на двух фотографиях. Проверяем выбранную модель и каждую рамку, сохраняем датасет и смотрим расход запроса.")),
    DemoDefinition(EXPLORER_ID, EXPLORER_TITLE, EXPLORER_INTRO, speech_text=EXPLORER_SPEECH),
)

# Films outside the course list that apply real Agent actions in the application.
AGENT_FILM_IDS = frozenset({
    "experimental.ros-film", "experimental.ros-film-autotune-authoring", "experimental.ros-film-autotune-replay",
    "experimental.shotcut-mcp-workflow", "experimental.intro-film-agent-authoring", "experimental.valve-agent-demo",
})


def shows_agent_actions_in_full(scenario_id):
    """Whether a run is shown to viewers and must present every Agent action to the end.

    The user default `optimized` display never holds the agent: the next action may cut a presentation
    short or skip it. `full` shows each action to the end, and the agent waits for that, so it works slower.
    """
    return scenario_id in AGENT_FILM_IDS or any(demo.scenario_id == scenario_id for demo in DEMONSTRATIONS)


# All routes in this course replay prepared Agent answers; choosing the course
# must never opt the user into an external-agent qualification scenario.
APPLIED_COURSE_IDS = (
    "demo.applied-capture", "demo.applied-coins", "demo.applied-color",
    "demo.applied-document", "demo.applied-learning", "demo.applied-code",
    "demo.applied-workspace", "demo.setup-models-accounts",
    "demo.agent-skills", "demo.context-feedback",
)

PRESENTATION_PARAMETERS = (
    P("editor_mode", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Редакторский запуск: запись жестов"), "bool", False),
    P("character_enabled", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Персонаж Скреп"), "bool", CHARACTER_ENABLED_DEFAULT),
    P("jokes_enabled", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Шутки в озвучке"), "bool", JOKES_ENABLED_DEFAULT),
    P("demo_script", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Редактор сцен (снимок JSON)"), "text", "", maximum=256000),
    P("show_hints", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Показывать подсказки"), "bool", False),
    P("narration_enabled", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Озвучивать подсказки"), "bool", True),
    P("narration_locale", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Язык озвучки"), "choice", "auto", choices=("auto", "ru-RU", "en-US", "zh-CN")),
    P("speed_percent", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Скорость демонстрации, %"), "int", 100, minimum=25, maximum=200),
    P("action_pause_percent", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Длительность пауз у действий, %"), "int", 100, minimum=50, maximum=200),
    P("intro_seconds", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Вступление, с"), "int", 7, minimum=3, maximum=30),
    P("video_fps", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Частота кадров видео"), "choice", "24", choices=("12", "24", "30")),
    P("video_steps", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Шаги для видеозаписи (ID через запятую)"), "text", "", maximum=4096),
    P("debug_capture_actions", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Отладка: снимок окна после каждого действия"), "bool", False),
)


def demo_plan(ids, options, *, model_limits=None, script_runtime_path="", saved_project_path="", script_documents=None):
    from .plans import RunPlan
    from .model_budget import ModelLimits
    ids = tuple(ids)
    definitions = {d.scenario_id: d for d in DEMONSTRATIONS}
    parameters = {}
    for scenario_id in ids:
        definition = definitions[scenario_id]
        values = {p.name: options.get(p.name, p.default) for p in PRESENTATION_PARAMETERS}
        if script_documents and scenario_id in script_documents:
            import json
            from .demo_authoring import validate_script
            script = validate_script(script_documents[scenario_id])
            if script["scenario_id"] != scenario_id:
                raise ValueError("Правки относятся к другой демонстрации")
            if script["scenes"]:
                values["demo_script"] = json.dumps(script, ensure_ascii=True, separators=(",", ":"))
        # Author-selected presentation defaults remain overridable by the panel.
        # A visual route must not silently request unpublished narration clips.
        for name in ("narration_enabled", "show_hints"):
            values[name] = options.get(name, getattr(definition, name))
        values["reduced_motion"] = options.get("reduced_motion", False)
        if definition.chapter:
            values.update(preset="full" if definition.chapter == "all" else "chapter",
                          chapter=definition.chapter, video=options.get("record_video", True),
                          script_runtime_path=script_runtime_path)
            if definition.chapter == 'project_code':
                values['saved_project_path'] = saved_project_path
        elif "record_video" in options:
            values["record_video"] = options["record_video"]
        parameters[scenario_id] = values
    return RunPlan(tuple(ids), parameters, model_limits=model_limits or ModelLimits()).validated()
