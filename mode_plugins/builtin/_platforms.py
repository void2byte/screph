"""Targets contributed by the bundled domain plugins, never by the host UI."""
from PySide6.QtCore import QT_TRANSLATE_NOOP
from mode_plugins.platforms import PlatformSpec


CV = PlatformSpec(
    "screph_cv", "Screph CV / Python",
    QT_TRANSLATE_NOOP("ModePlatforms", "Самостоятельная обработка изображений на Python и материалы проекта."),
    artifact_kind="cv_program",
    guidance="Использовать сохранённый CV-контракт, входное изображение и координаты результата. Не заменять отсутствующую схему распознавания заглушкой.",
    requirements=("Исполняемая схема распознавания", "Зависимости выбранных CV-операций"),
)
ROS2 = PlatformSpec(
    "ros2", "ROS 2",
    QT_TRANSLATE_NOOP("ModePlatforms", "Пакет ROS 2 для обработки изображений. Настройте тему камеры и проверьте сообщения результата."),
    project_consumer="ros2", artifact_kind="ros2_cv_package",
    guidance="Использовать существующий ROS 2 экспорт CV. Зафиксировать дистрибутив, темы, QoS, frame_id и контракт сообщений. Пиксели не являются метрами или позой робота; преобразование требует калибровки и TF.",
    requirements=("Дистрибутив ROS 2", "Тема камеры и QoS", "Калибровка и TF для метрических координат"),
    docs_url="https://docs.ros.org/en/jazzy/",
)
AUTOMATION = PlatformSpec(
    "screph_automate", "Screph Automation",
    QT_TRANSLATE_NOOP("ModePlatforms", "Программа автоматизации с выбранными пользователем средствами ввода Screph."),
    project_consumer="screph_automate", artifact_kind="automation_program",
    guidance="Использовать automation_runtime и сохранённые настройки ввода. Выполнение — отдельное действие пользователя.",
)
PYAUTOGUI = PlatformSpec(
    "pyautogui", "PyAutoGUI",
    QT_TRANSLATE_NOOP("ModePlatforms", "Python-программа автоматизации GUI для PyAutoGUI."),
    project_consumer="pyautogui", artifact_kind="automation_program",
    guidance="Подготовить программу для PyAutoGUI. Проверить масштаб экрана, координаты, поиск элементов и остановку перед выполнением.",
    requirements=("PyAutoGUI в целевой среде", "Масштаб и разрешение экрана"),
    docs_url="https://pyautogui.readthedocs.io/en/latest/",
)
NAV2 = PlatformSpec(
    "ros2_nav2", "ROS 2 / Nav2",
    QT_TRANSLATE_NOOP("ModePlatforms", "Контракт интеграции наземного робота с Nav2. Предметный режим пока отложен."),
    project_consumer="ros2", artifact_kind="navigation_integration_brief",
    guidance="Не превращать 2D-наблюдения в команды движения. Для Nav2 требуются карта, локализация, TF map/odom/base_link, footprint и проверенный интерфейс навигационных действий.",
    requirements=("Карта и локализация", "TF map/odom/base_link", "Модель и габариты робота"),
    docs_url="https://docs.nav2.org/",
)
