"""Finite, engine-independent vocabulary for authored character performances."""
from dataclasses import dataclass

from PySide6.QtCore import QT_TRANSLATE_NOOP


@dataclass(frozen=True)
class CharacterAction:
    name: str
    label: str
    group: str
    seconds: float = 2.
    emotion: str = "friendly"
    target: bool = False


# Labels are translated by the consuming UI in CharacterActionCatalog context.
ACTION_CATALOG = (
    CharacterAction("wave", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Помахать"), "greeting", 2.2, "happy"),
    CharacterAction("bow", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Поклониться"), "greeting", 2.3),
    CharacterAction("salute", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Отдать честь"), "greeting", 2.1, "focused"),
    CharacterAction("nod", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Кивнуть"), "explanation", 1.5),
    CharacterAction("shake_head", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Покачать головой"), "explanation", 1.6, "curious"),
    CharacterAction("explain", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Объяснить руками"), "explanation", 3., "focused"),
    CharacterAction("point_both", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Указать двумя руками"), "explanation", 2.3, "focused", True),
    CharacterAction("present", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Представить элемент"), "explanation", 2.5, "happy", True),
    CharacterAction("measure", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Показать размер элемента"), "explanation", 2.6, "focused", True),
    CharacterAction("compare", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Сопоставить варианты"), "explanation", 2.8, "curious"),
    CharacterAction("shrug", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Пожать плечами"), "explanation", 2.1, "curious"),
    CharacterAction("think", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Задуматься"), "work", 3., "curious"),
    CharacterAction("wait", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Ждать, сверяясь с часами"), "work", 3., "focused"),
    CharacterAction("listen", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Прислушаться"), "work", 2.5, "curious"),
    CharacterAction("search", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Осмотреться с лупой"), "work", 3., "focused"),
    CharacterAction("thumbs_up", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Палец вверх"), "reaction", 2., "happy"),
    CharacterAction("peace", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Жест победы"), "reaction", 2., "happy"),
    CharacterAction("celebrate", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Порадоваться"), "reaction", 2.6, "happy"),
    CharacterAction("success", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Отпраздновать успех"), "reaction", 2.4, "happy"),
    CharacterAction("error", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Показать затруднение"), "reaction", 2.3, "surprised"),
    CharacterAction("facepalm", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Закрыть лицо ладонью"), "humor", 2.8, "sleepy"),
    CharacterAction("nervous", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Нервно потирать руки"), "humor", 3., "curious"),
    CharacterAction("nervous_smoke", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Нервно прикурить и вздохнуть"), "humor", 4.8, "curious"),
    CharacterAction("coffee", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Сделать глоток кофе"), "humor", 3.8),
    CharacterAction("dance", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Станцевать"), "humor", 3.4, "happy"),
    CharacterAction("stretch", QT_TRANSLATE_NOOP("CharacterActionCatalog", "Потянуться"), "humor", 3., "sleepy"),
)
ACTION_BY_NAME = {action.name: action for action in ACTION_CATALOG}
EDITOR_ACTIONS = frozenset(ACTION_BY_NAME)
TARGET_ACTIONS = frozenset(action.name for action in ACTION_CATALOG if action.target)
SIMPLE_ACTIONS = frozenset({"wave", "celebrate", "thumbs_up", "peace"})
