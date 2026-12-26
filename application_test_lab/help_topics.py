"""Finite connections between interface blocks and existing demonstrations."""
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP


@dataclass(frozen=True)
class HelpTopic:
    key: str
    title: str
    description: str
    scenario_ids: tuple[str, ...]


_TOPICS = (
    HelpTopic("feedback", QT_TRANSLATE_NOOP("DemonstrationHelp", "Сообщение разработчику"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Выберите элементы интерфейса и вставьте ссылки на них в нужное место сообщения. Правый клик по ссылке позволяет выбрать дополнительные данные. Для проблемы укажите шаги, ожидаемый и фактический результат; для предложения — затруднение и желаемое улучшение."),
              ("demo.context-feedback",)),
    HelpTopic("overview", QT_TRANSLATE_NOOP("DemonstrationHelp", "Рабочая область Screph"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Здесь вы выбираете источник изображения, размечаете объекты, обрабатываете области и сохраняете результаты в проекте."),
              ("demo.applied-workspace", "demo.program-overview", "demo.documentation-surfaces")),
    HelpTopic("canvas", QT_TRANSLATE_NOOP("DemonstrationHelp", "Разметка на Canvas"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Инструменты создают области поиска, образцы, признаки и связи. Выбранный элемент можно уточнить на изображении и сохранить вместе с проектом."),
              ("demo.applied-coins", "demo.canvas-project", "demo.canvas-project-map", "demo.canvas-multiselect",
               "demo.canvas-profile-screph", "demo.canvas-profile-click_create")),
    HelpTopic("inspection", QT_TRANSLATE_NOOP("DemonstrationHelp", "Информация об элементе"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Панель показывает свойства выбранного элемента, его связи и результаты обработки. Выберите область на Canvas, чтобы проверить её описание и маску."),
              ("demo.guided-tour",)),
    HelpTopic("capture", QT_TRANSLATE_NOOP("DemonstrationHelp", "Источники и кадры"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Выберите окно или видео, настройте получение кадров и передайте нужное изображение на Canvas для разметки и обработки."),
              ("demo.applied-capture", "demo.screen-capture", "demo.video-import", "demo.screen-capture-codex")),
    HelpTopic("recording", QT_TRANSLATE_NOOP("DemonstrationHelp", "Запись окна и хранение кадров"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Выберите учебное окно, настройте частоту записи и проверьте сохранённые кадры и кэш просмотра."),
              ("demo.applied-capture", "demo.screen-capture", "demo.screen-capture-codex")),
    HelpTopic("video", QT_TRANSLATE_NOOP("DemonstrationHelp", "Выбор кадра видео"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Откройте видео, найдите кадр события и передайте его на Canvas."),
              ("demo.video-import",)),
    HelpTopic("sequence-scenes", QT_TRANSLATE_NOOP("DemonstrationHelp", "Границы сцен в последовательности"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Учебный маршрут сравнивает два запуска поиска границ сцен на одной серии. Финальная проверка сохранённого эксперимента находится в разработке."),
              ("demo.sequence-scene-boundaries",)),
    HelpTopic("processing", QT_TRANSLATE_NOOP("DemonstrationHelp", "Компьютерное зрение"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Операции и схемы обработки вычисляют маски и другие результаты для выбранной области. Измените параметры, запустите расчёт и сравните результат с исходным изображением."),
              ("demo.processing-panel", "demo.cv-lighting", "demo.cv-graph", "demo.canvas-comparison", "demo.cv-methods", "demo.cv-pipeline",
               "demo.applied-coins", "demo.applied-color", "demo.applied-document")),
    HelpTopic("cv-lighting", QT_TRANSLATE_NOOP("DemonstrationHelp", "Освещение и тон"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Откройте большой редактор, настройте тон, сравните исходник и результат и проверьте автоматическое предложение. Примените параметры, затем запустите обработку."),
              ("demo.cv-lighting",)),
    HelpTopic("dataset", QT_TRANSLATE_NOOP("DemonstrationHelp", "Датасет"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Датасет хранит учебные изображения и их классы. Здесь можно импортировать образцы, проверить разметку и исключить неподходящие изображения перед обучением."),
              ("demo.applied-learning", "demo.datasets")),
    HelpTopic("dataset-agent", QT_TRANSLATE_NOOP("DemonstrationHelp", "Разметка датасета с агентом"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Попросите агента предложить классы и рамки, проверьте результат и сохраните подтверждённую разметку в датасете."),
              ("agent.annotation-demo.external", "demo.datasets")),
    HelpTopic("cv-code", QT_TRANSLATE_NOOP("DemonstrationHelp", "Операция «Код Python»"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Задайте вход изображения и выходы операции, выполните код и проверьте маску и текстовый результат."),
              ("demo.cv-code-method",)),
    HelpTopic("cv-ai", QT_TRANSLATE_NOOP("DemonstrationHelp", "Операция «Запрос к модели VLM»"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Выберите модель общего назначения с поддержкой изображений. Разрешите отправку области и проверьте ответ модели."),
              ("demo.cv-ai-method",)),
    HelpTopic("cv-edges", QT_TRANSLATE_NOOP("DemonstrationHelp", "Контуры и пороги Canny"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Сравните пороги выделения контуров и проверьте актуальность пересчитанной маски."),
              ("demo.cv-methods", "demo.cv-practice-edges")),
    HelpTopic("cv-color", QT_TRANSLATE_NOOP("DemonstrationHelp", "Обработка по цвету"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Настройте выделение по цвету и сравните результат на учебном изображении."),
              ("demo.cv-practice-color", "demo.applied-color")),
    HelpTopic("cv-threshold", QT_TRANSLATE_NOOP("DemonstrationHelp", "Адаптивный порог"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Сравните параметры адаптивного порога и полученные маски."),
              ("demo.cv-practice-threshold", "demo.applied-document")),
    HelpTopic("cv-pipeline", QT_TRANSLATE_NOOP("DemonstrationHelp", "Схема обработки"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Соберите шаги обработки в схему, запустите её и проверьте результаты."),
              ("demo.applied-color", "demo.cv-pipeline")),
    HelpTopic("code", QT_TRANSLATE_NOOP("DemonstrationHelp", "Screph Code"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Редактор открывает код и материалы сохранённого проекта. Настроенный агент помогает подготовить программу, а запуск позволяет проверить её результат."),
              ("demo.applied-code", "demo.project-code", "demo.explorer-agent")),
    HelpTopic("agent-skills", QT_TRANSLATE_NOOP("DemonstrationHelp", "Навыки агентов"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "В настройках Агента откройте вкладку «Навыки». Настройте доступность навыков по режиму программы или во всех режимах. Выберите общий набор для Агента и Screph Code, рекомендованную специализацию или доступ Агента к навыкам Code. Просмотр для выбранного агента и режима меняет только каталог. Индивидуальное правило выбранного навыка заменяет рекомендации режимов и общий набор агентов; примените его явно или сбросьте. Исключённый источник и отключение в профиле Codex сохраняют силу. Изменения действуют со следующего запроса."),
              ("demo.agent-skills",)),
    HelpTopic("mcp", QT_TRANSLATE_NOOP("DemonstrationHelp", "Работа через MCP"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Внешний агент запускает свой экземпляр Screph, подключается к нему через MCP и работает в своей ветке проекта. Схема показывает подключение, задачу, показ действий, работу нескольких агентов, слияние и выход."),
              ("demo.mcp-practice",)),
    HelpTopic("connections", QT_TRANSLATE_NOOP("DemonstrationHelp", "Подключения и модели"),
              QT_TRANSLATE_NOOP("DemonstrationHelp", "Настройки связывают аккаунты, подключения, модели и локальные среды с задачами: обработкой изображений, работой агента, кодом и голосовым вводом."),
              ("demo.setup-models-accounts",)),
)


def get_topic(key: str) -> HelpTopic:
    source = next((topic for topic in _TOPICS if topic.key == key), None)
    if source is None:
        raise KeyError(f"Unknown demonstration help topic: {key}")
    return HelpTopic(source.key, QCoreApplication.translate("DemonstrationHelp", source.title),
                     QCoreApplication.translate("DemonstrationHelp", source.description), source.scenario_ids)
