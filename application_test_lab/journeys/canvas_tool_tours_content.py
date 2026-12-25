"""Finite authoring and spoken texts for the Canvas tool tours."""
from PySide6.QtCore import QT_TRANSLATE_NOOP

# One tour per way of working with the universal tool. The scenario IDs keep
# their published form "demo.canvas-profile-<tour>": the website export and the
# recorded movies refer to them.
TOUR_IDS = ("screph", "click_create")


def scenario_id(tour: str) -> str:
    return f"demo.canvas-profile-{tour}"


def tour_of(scenario: str) -> str:
    return scenario.removeprefix("demo.canvas-profile-")

# The first text is visible; the second is the authored speech for the same action.
SCENES = {
    "screph": (
        ("select", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Универсальный инструмент: выбрать рамку"),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Клик по существующей рамке выбирает её. Перетаскивание внутри перемещает, а на границе меняет размер."),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кликните по рамке универсальным инструментом. Внутри её можно переместить, а за границу изменить размер.")),
        ("create", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Клавиша C: создать поверх объекта"),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Удерживаем C и протягиваем новую рамку поверх существующей: жест принудительно создаёт область."),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Удерживайте клавишу си и протяните новую рамку поверх старой. Это создание, даже если указатель попал в объект.")),
    ),
    "click_create": (
        ("create", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Два клика задают углы рамки"),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Первый клик запускает прямоугольник. Движение без зажатой кнопки показывает размер, второй клик завершает его."),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Кликните первый угол, переведите указатель без зажатой кнопки и кликните второй угол рамки.")),
        ("select", QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Alt: выбрать готовый объект"),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Alt-клик по готовой рамке выбирает её. За тело выбранную рамку можно перетащить для исправления."),
         QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Удерживайте альт и кликните по рамке, чтобы выбрать её для исправления.")),
    ),
}

INTRO = {
    "screph": (QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Screph: выбор и создание"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Универсальный инструмент выбирает и редактирует рамки; C временно переключает жест на создание.")),
    "click_create": (QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Создание по кликам"), QT_TRANSLATE_NOOP("ApplicationTestLabCatalog", "Первый клик начинает фигуру, второй завершает. Alt-клик выбирает готовый объект.")),
}
