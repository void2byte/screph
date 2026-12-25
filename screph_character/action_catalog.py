"""Finite, engine-independent vocabulary for authored character performances."""
from dataclasses import dataclass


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
    CharacterAction("wave", "Помахать", "greeting", 2.2, "happy"),
    CharacterAction("bow", "Поклониться", "greeting", 2.3),
    CharacterAction("salute", "Отдать честь", "greeting", 2.1, "focused"),
    CharacterAction("nod", "Кивнуть", "explanation", 1.5),
    CharacterAction("shake_head", "Покачать головой", "explanation", 1.6, "curious"),
    CharacterAction("explain", "Объяснить руками", "explanation", 3., "focused"),
    CharacterAction("point_both", "Указать двумя руками", "explanation", 2.3, "focused", True),
    CharacterAction("present", "Представить элемент", "explanation", 2.5, "happy", True),
    CharacterAction("measure", "Показать размер элемента", "explanation", 2.6, "focused", True),
    CharacterAction("compare", "Сопоставить варианты", "explanation", 2.8, "curious"),
    CharacterAction("shrug", "Пожать плечами", "explanation", 2.1, "curious"),
    CharacterAction("think", "Задуматься", "work", 3., "curious"),
    CharacterAction("wait", "Ждать, сверяясь с часами", "work", 3., "focused"),
    CharacterAction("listen", "Прислушаться", "work", 2.5, "curious"),
    CharacterAction("search", "Осмотреться с лупой", "work", 3., "focused"),
    CharacterAction("thumbs_up", "Палец вверх", "reaction", 2., "happy"),
    CharacterAction("peace", "Жест победы", "reaction", 2., "happy"),
    CharacterAction("celebrate", "Порадоваться", "reaction", 2.6, "happy"),
    CharacterAction("success", "Отпраздновать успех", "reaction", 2.4, "happy"),
    CharacterAction("error", "Показать затруднение", "reaction", 2.3, "surprised"),
    CharacterAction("facepalm", "Закрыть лицо ладонью", "humor", 2.8, "sleepy"),
    CharacterAction("nervous", "Нервно потирать руки", "humor", 3., "curious"),
    CharacterAction("nervous_smoke", "Нервно прикурить и вздохнуть", "humor", 4.8, "curious"),
    CharacterAction("coffee", "Сделать глоток кофе", "humor", 3.8),
    CharacterAction("dance", "Станцевать", "humor", 3.4, "happy"),
    CharacterAction("stretch", "Потянуться", "humor", 3., "sleepy"),
)
ACTION_BY_NAME = {action.name: action for action in ACTION_CATALOG}
EDITOR_ACTIONS = frozenset(ACTION_BY_NAME)
TARGET_ACTIONS = frozenset(action.name for action in ACTION_CATALOG if action.target)
SIMPLE_ACTIONS = frozenset({"wave", "celebrate", "thumbs_up", "peace"})
