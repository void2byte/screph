"""Static scenario metadata, usable without importing application or ML widgets."""

from PySide6.QtCore import QT_TRANSLATE_NOOP

from .contracts import ScenarioDefinition, ScenarioParameter
from .guided_tour.catalog import GUIDED_TOUR_SCENARIOS


CANVAS_PARAMETERS = (
    ScenarioParameter("frame_kind", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Тип рамок"), "choice", "all", choices=("all", "ordinary", "dataset", "feature")),
    ScenarioParameter("step_delay_ms", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Пауза между действиями, мс"), "int", 80, minimum=10, maximum=2000),
    ScenarioParameter("screenshots", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохранять снимки"), "bool", True),
)

CANVAS_SCENARIOS = tuple(
    ScenarioDefinition(
        scenario_id, "Canvas", title, description, seconds,
        default_selected=False, mutates_workspace=True,
        capability="element-selection", parameters=(
            CANVAS_PARAMETERS[1:] if scenario_id in {"canvas.visibility", "canvas.dataset-panel"}
            else CANVAS_PARAMETERS
        ),
    )
    for scenario_id, title, description, seconds in (
        ("canvas.frame-selection", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбор и подсветка рамок"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет вложенные рамки, совпадение подсветки и выбора, клик вне рамок и скрытые объекты."), 12),
        ("canvas.context-menu", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекстное меню"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открывает настоящее меню правым кликом для рамок со связями и без них; проверяет удаление связи и отмену."), 15),
        ("canvas.move-undo", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Перемещение и история"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет одиночный клик, перенос зажатой кнопкой и восстановление геометрии через Undo/Redo."), 12),
        ("canvas.resize", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Изменение размера"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет границы рамок в универсальном инструменте, изменение размера и отмену незавершённого жеста."), 12),
        ("canvas.relations", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Назначение связей"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбирает рамку, начинает связь кнопкой ↗, проверяет подсветку цели и отмену; создаёт связь между объектами."), 15),
        ("canvas.visibility", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Видимость и F6"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет текущий источник, индивидуальное скрытие и переключение рамок клавишами F6/Shift+F6."), 12),
        ("canvas.dataset-panel", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Canvas и вкладка датасетов"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбирает область датасета на Canvas и переключает её видимость настоящим флажком панели."), 12),
        ("canvas.creation", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создание новой области"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Рисует область мышью через выбранный инструмент, проверяет геометрию, отсутствие лишних связей и историю."), 15),
    )
)


SCENARIOS = (
    *GUIDED_TOUR_SCENARIOS,
    ScenarioDefinition(
        "agent.codex-desktop.external", "External",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Codex Desktop: задачи через MCP"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Настоящая кнопка Агента передаёт выбранную задачу в установленный Codex Desktop. Проверяются навыки и чтение состояния владельцев либо подтверждённое перемещение Canvas с продолжением. Оператор нажимает Send; внешний Desktop не учитывается managed-native budget."),
        3240, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            ScenarioParameter("allow_external_desktop", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Разрешить внешний Desktop без учёта модельного расхода Lab"), "bool", False),
            ScenarioParameter("task_case", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Задача внешнего агента"), "choice", "canvas_move", choices=("canvas_move", "canvas_skills", "cv_inspection", "capture_inspection", "settings_inspection", "project_inspection")),
            ScenarioParameter("check_shared_workspace", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверить второй переход и изоляцию общего workspace"), "bool", False),
            ScenarioParameter("timeout_seconds", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Время работы модели после первого вызова, с"), "int", 540, minimum=300, maximum=600),
            ScenarioParameter("operator_startup_seconds", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ожидание доверия папке и Send, с"), "int", 1800, minimum=60, maximum=1800),
            ScenarioParameter("operator_review_seconds", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Ожидание подтверждения в Screph, с"), "int", 600, minimum=60, maximum=600),
            *CANVAS_PARAMETERS[1:],
        ),
    ),
    ScenarioDefinition(
        "app.llm-settings.ux", "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "LLM: подключения и назначение моделей"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет настоящую вкладку LLM: видимые команды Codex, поля подключения, ручной профиль, общую модель и отдельное назначение после обновления. Сохраняет снимки и геометрию; сеть, вход и установка не запускаются."),
        60, default_selected=False, mutates_workspace=True,
    ),
    ScenarioDefinition(
        "plugins.agent-authoring.external", "External",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Агент: создание личного плагина по CDK"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создаёт личную папку через Расширения, отправляет настоящую задачу из Screph Code и проверяет авторство интерфейса по поставленному CDK. Подключение проверяется отдельным сценарием."),
        120, default_selected=False, mutates_workspace=True,
        parameters=CANVAS_PARAMETERS[1:] + (
            ScenarioParameter("profile_id", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ID настроенного профиля Code"), "text", "", maximum=120),
        ),
    ),
    ScenarioDefinition(
        "app.feedback.agent-tasks", "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекст интерфейса: задача Screph Code"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбирает элементы настоящего интерфейса и передаёт одобренный контекст в новую задачу Screph Code без автоматической отправки."),
        120, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=CANVAS_PARAMETERS[1:] + (
            ScenarioParameter("support_roundtrip", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверить переход из поддержки к Агенту"), "bool", True),
        ),
    ),
    ScenarioDefinition(
        "app.program-mode.projection", "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Режимы программы: согласованная проекция"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Переключает General, GUI Automation, Industrial и UAV настоящими кнопками общих настроек; проверяет сохранность схемы, модели и профиля, недоступность Ground Robotics и повторное открытие настроек без запуска вычислений."),
        60, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(ScenarioParameter(
            "inspect_surfaces", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверить все задачи Learning и видимые панели"),
            "bool", False,
        ),),
    ),
    ScenarioDefinition(
        "app.feedback.journey", "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекстная обратная связь: полный маршрут"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет выбор, карточки, две темы, отмену и отправку через настоящий helper в локальный тестовый сервер с проверенным receipt и повтором без дубликата."),
        90, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            CANVAS_PARAMETERS[1], CANVAS_PARAMETERS[2],
            ScenarioParameter("screen_index", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Индекс экрана"), "int", 0, minimum=0, maximum=7),
            ScenarioParameter("latency_budget_ms", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Бюджет отклика, мс"), "int", 250, minimum=20, maximum=5000),
        ),
    ),
    ScenarioDefinition(
        "capture.screen-responsiveness",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Захват"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запись экрана: отзывчивость Selector"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Записывает экран через кнопки таймлайна, проверяет задержки GUI и последний кадр Canvas."),
        60, default_selected=False, mutates_workspace=True,
    ),
    ScenarioDefinition(
        "capture.action-sequence",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Захват"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запись по событиям ввода"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбирает способ записи «По событиям ввода», кликает и печатает через системный ввод в отдельном тестовом приложении, проверяет кадры фаз, дорожку действий, паузу и файлы серии."),
        90, default_selected=False, mutates_workspace=True,
        parameters=(
            ScenarioParameter("provider", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Источник событий ввода"), "choice", "ll_hooks", choices=("ll_hooks", "raw_input", "polling")),
            ScenarioParameter("windows_ui", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контекст Windows UI"), "bool", True),
            ScenarioParameter("capture_scope", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Область захвата"), "choice", "selected_region", choices=("selected_region", "follow_active_window")),
        ),
    ),
    ScenarioDefinition(
        "cv.help.curriculum",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Интерфейс CV"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "CV: уроки и демонстрации"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет три изолированных показа, паузу и ручной перехват, уроки HSV и локального порога и отдельную историю попыток."),
        180, default_selected=False, mutates_workspace=True, capability="roi-analysis",
    ),
    ScenarioDefinition(
        "cv.help.edges-practice",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Интерфейс CV"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "CV: интерактивная практика"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открывает упражнение, рисует ROI, сравнивает реальные результаты Canny и выполняет самостоятельную попытку на другом изображении."),
        120, default_selected=False, mutates_workspace=True, capability="roi-analysis",
    ),
    ScenarioDefinition(
        "cv.panel.navigation",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Интерфейс CV"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "CV: режимы, размеры и языки"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открывает панель компьютерного зрения в живом Selector, проверяет навигацию и сохраняет геометрию и снимки четырёх режимов, двух тем и трёх языков."),
        90, default_selected=False, capability="roi-analysis",
    ),
    ScenarioDefinition(
        "cv.authoring-to-detection.synthetic",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Полный цикл Screph"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Разметка → Canny → код → поиск объекта"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Размечает изображение и настраивает Canny. Ожидает код агента по изображению и короткому заданию, затем проверяет поиск в окне «Запуск и проверка»: исходный объект, перенос и отсутствие."),
        720, default_selected=False, mutates_workspace=True, capability="element-selection",
        parameters=(
            CANVAS_PARAMETERS[1],
            ScenarioParameter("coding_backend", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кодовый агент"), "choice", "controller", choices=("controller", "codex")),
            ScenarioParameter("cursor_backend", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверка перемещения курсора"), "choice", "disabled", choices=("disabled", "selected", "windows_diagnostic")),
            ScenarioParameter("threshold1", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Canny: нижний порог"), "int", 45, minimum=0, maximum=255),
            ScenarioParameter("threshold2", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Canny: верхний порог"), "int", 135, minimum=1, maximum=255),
        ),
    ),
    ScenarioDefinition(
        "app.icon-motion",
        "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Анимация иконок"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет SVG-анимацию навигации настроек и инструмента Polygon в живом main.py."),
        12,
        default_selected=False,
        capability="element-selection",
    ),
    ScenarioDefinition(
        "app.settings.navigation",
        "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Навигация по настройкам главного окна"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открывает остальные страницы и вложенные вкладки, сохраняет геометрию и снимки без запуска рабочих операций."),
        90,
        default_selected=False,
        parameters=(ScenarioParameter(
            "profile_steps", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Профиль медленных переходов"),
            "bool", False,
        ),),
    ),
    ScenarioDefinition(
        "app.window-lifecycle",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск приложения"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Скрытие и повторное открытие настроек"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Три цикла закрытия и открытия настроек при видимом Selector без потери подписок; завершение процесса проверяет владелец Test Lab."),
        3,
        default_selected=False,
    ),
    ScenarioDefinition(
        "app.ui-web-export", "GUI",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Экспорт интерфейса в веб"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраняет структуру настоящих панелей настроек, их значения и контрольные снимки для общего веб-компонента."),
        60, default_selected=False,
        parameters=(
            ScenarioParameter("surface", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Панель"), "choice", "all", choices=("all", "general", "selection", "canvas")),
            ScenarioParameter("theme", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Тема"), "choice", "both", choices=("both", "light", "dark")),
        ),
    ),
    ScenarioDefinition(
        "app.startup.composition",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запуск приложения"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Стандартная композиция Screph"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет главное окно, tray, настройки и voice runtime после запуска main.py."),
        1,
    ),
    ScenarioDefinition(
        "voice.runtime.contract",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Речь"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контракт голосовой сессии"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет реальный voice runtime и снимок его настроек без доступа к микрофону."),
        1,
        capability="speech",
    ),
    ScenarioDefinition(
        "selector.canvas.contract",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Selector и Canvas"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открытие Selector и сохранность Canvas"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открывает Selector штатным tray-действием и проверяет основные контроллеры Canvas."),
        8,
        capability="element-selection",
    ),
    ScenarioDefinition(
        "selector.annotation.tools",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Selector и Canvas"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Инструменты ML-разметки на Canvas"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет регистрацию инструментов detection/segmentation без замены центрального Canvas."),
        1,
        capability="element-selection",
    ),
    ScenarioDefinition(
        "selector.dataset-visibility",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Selector и Canvas"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Чекбоксы видимости областей датасетов"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Переключает флажки на живом дереве датасетов восстановленного проекта и проверяет Canvas и штатное автосохранение."),
        60,
        default_selected=False,
        mutates_workspace=True,
        capability="element-selection",
    ),
    ScenarioDefinition(
        "selector.selection-autosave-canny",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Selector и Canvas"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выделение, автонастройка Canny и автосохранение"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Рисует три области мышью, проверяет автоматическую обработку и сохранение проекта при работающей диагностике."),
        90,
        default_selected=False,
        mutates_workspace=True,
        capability="roi-analysis",
        parameters=(ScenarioParameter(
            "simplified_mode", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Упрощённый режим"),
            "bool", False,
        ),),
    ),
    ScenarioDefinition(
        "roi.workspace.contract",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ROI и анализ"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Контракт маршрута Canvas → ROI"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет инспектор изображения, источник области обработки и привязку главной панели компьютерного зрения."),
        1,
        capability="roi-analysis",
    ),
    ScenarioDefinition(
        "learning.demo.dataset",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: данные"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открытие учебного датасета"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Открывает через GUI обычный редактируемый draft из 300 цветных фотографий Flowers mini."),
        2,
        mutates_workspace=True,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.canvas-region-to-dataset",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: данные"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Живой маршрут Canvas → датасет"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создаёт область на настоящем Canvas, проводит её через быстрый handoff и проверяет classification crop без замены изображения."),
        3,
        mutates_workspace=True,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.roi-result-to-dataset",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: данные"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Живой маршрут Canvas → ROI → датасет"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Сохраняет канонический ROI bundle и передаёт его через настоящий handoff в classification-датасет."),
        4,
        mutates_workspace=True,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.demo.edit-label",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: данные"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Изменение класса через GUI"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выбирает миниатюру и переключает её класс настоящей кнопкой панели датасета."),
        2,
        mutates_workspace=True,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.runtime.probe",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: обучение"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверка PyTorch-среды"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Запускает настоящий ML worker probe для выбранной classification-модели."),
        20,
        default_selected=False,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.model.integration-ui",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: готовая модель"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Интеграция модели в конечную программу"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проверяет упрощённый и расширенный режимы, проектный список моделей и несжимаемую панель."),
        1,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.training.quick",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: обучение"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Одно короткое обучение"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Проходит DatasetVersion, preview, supervisor, одну CPU-эпоху и историю запуска."),
        45,
        default_selected=False,
        mutates_workspace=True,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.training.f8-suite",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: обучение"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Полный F8-набор: два обучения"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Нажимает действие F8 и последовательно выполняет baseline и augmentation."),
        100,
        default_selected=False,
        mutates_workspace=True,
        capability="ml",
    ),
    ScenarioDefinition(
        "learning.training-candidate.automation-runtime",
        "ML + Run and inspect",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Обучение → кандидат → проверка"),
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Выполняет короткое реальное обучение, открывает candidate manifest кнопкой «Проверка модели» и проверяет prediction/lifecycle на точном изображении."),
        90,
        default_selected=False,
        mutates_workspace=True,
        capability="ml-runtime",
    ),
) + tuple(
    ScenarioDefinition(
        f"cv.image-workflow.{image_id}",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "CV: живой полный цикл"),
        {
            "coffee": QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Coffee: область, операции, схема и код"),
            "camera": QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Camera: область, операции, схема и код"),
        }[image_id],
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Импортирует изображение, рисует ROI, применяет Canny, адаптивный порог и цепочку обработки; сохраняет проект и проверяет исполнение его Python-кода."),
        90,
        default_selected=False,
        mutates_workspace=True,
        capability="roi-analysis",
    )
    for image_id in ("coffee", "camera")
) + tuple(
    ScenarioDefinition(
        f"learning.training-evaluation.{task}",
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "ML: полный цикл трёх задач"),
        {
            "classification": QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Classification: обучение и финальная проверка"),
            "detection": QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Detection: обучение и финальная проверка"),
            "segmentation": QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Segmentation: обучение и финальная проверка"),
        }[task],
        QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Подготовленный учебный датасет → GUI preview → две CPU-эпохи → история → locked-test оценка и проверка артефактов."),
        600,
        default_selected=False,
        mutates_workspace=True,
        capability="ml",
    )
    for task in ("classification", "detection", "segmentation")
)



def scenario_catalog() -> tuple[ScenarioDefinition, ...]:
    from .journeys.catalog import SCENARIOS as JOURNEYS
    from .demonstrations import DEMONSTRATIONS
    from .intro_film import experimental_definitions
    import os
    ros_film = ()
    if os.environ.get("SCREPH_ROS_FILM_EXPERIMENTS") == "1":
        from .ros_film import experimental_definitions as ros_film_definitions
        ros_film = ros_film_definitions()
        from .ros_quick import definitions as ros_quick_definitions
        ros_film += ros_quick_definitions()

    from .cnc_vision import definitions as cnc_definitions
    from .wood_toolpaths import definitions as wood_definitions
    from .plugin_scenario_catalog import definitions as plugin_definitions
    from .plugin_conformance_catalog import definitions as conformance_definitions
    from .plugin_authoring_film import definitions as plugin_film_definitions
    from .shotcut_mcp_film import definitions as shotcut_mcp_definitions
    from .canvas_map_demo import agent_project_film
    agent_project = agent_project_film()
    definitions = (SCENARIOS + CANVAS_SCENARIOS + JOURNEYS
                   + experimental_definitions() + ros_film + cnc_definitions() + wood_definitions()
                   + plugin_definitions() + conformance_definitions() + plugin_film_definitions()
                   + shotcut_mcp_definitions()
                   + (agent_project.definitions() if agent_project is not None else ()))
    demo_ids = {item.scenario_id for item in DEMONSTRATIONS}
    demos = {item.scenario_id: item for item in definitions if item.scenario_id in demo_ids}
    # The general test selector and the dedicated demo tab share one sequence.
    first = next(index for index, item in enumerate(definitions) if item.scenario_id in demo_ids)
    return (definitions[:first]
            + tuple(demos[item.scenario_id] for item in DEMONSTRATIONS)
            + tuple(item for item in definitions[first:] if item.scenario_id not in demo_ids))
