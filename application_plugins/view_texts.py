"""Plain words for view adjustments, shared by the list and by the small dialog of one control."""

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from . import view_adjustments as engine
from . import view_rules as rules

_WINDOWS = {
    "selector": "Selector",
    "settings": QT_TRANSLATE_NOOP("ViewAdjustments", "Настройки"),
    "code": "Screph Code",
    "runtime": QT_TRANSLATE_NOOP("ViewAdjustments", "Запуск и проверка"),
    "project_map": QT_TRANSLATE_NOOP("ViewAdjustments", "Карта проекта"),
    "agent": QT_TRANSLATE_NOOP("ViewAdjustments", "Агент"),
}
_REASONS = {
    rules.CLOSED_WINDOW: QT_TRANSLATE_NOOP(
        "ViewAdjustments", "Окно настроек не меняется: через него всё возвращают."),
    rules.PROTECTED: QT_TRANSLATE_NOOP(
        "ViewAdjustments", "Этот элемент всегда остаётся на своём месте и под своим именем."),
    rules.MANAGED: QT_TRANSLATE_NOOP("ViewAdjustments", "Программа сама управляет этим элементом."),
    rules.WARNING_NAME: QT_TRANSLATE_NOOP(
        "ViewAdjustments", "Название предупреждает о действии, поэтому его нельзя менять."),
    rules.HOLDS_PROTECTED: QT_TRANSLATE_NOOP(
        "ViewAdjustments", "Внутри есть кнопки, которые должны быть всегда под рукой."),
    rules.WINDOW_PART: QT_TRANSLATE_NOOP("ViewAdjustments", "Это часть самого окна."),
    rules.NO_CAPTION: QT_TRANSLATE_NOOP("ViewAdjustments", "У элемента нет подписи."),
}
_OPERATIONS = {
    "hide": QT_TRANSLATE_NOOP("ViewAdjustments", "Скрыть"),
    "rename": QT_TRANSLATE_NOOP("ViewAdjustments", "Назвать «{}»"),
    "min_width": QT_TRANSLATE_NOOP("ViewAdjustments", "Ширина не меньше {} точек"),
}
_STATES = {
    engine.APPLIED: "",
    engine.CLOSED: QT_TRANSLATE_NOOP("ViewAdjustments", "окно сейчас закрыто"),
    engine.MISSING: QT_TRANSLATE_NOOP("ViewAdjustments", "не найдено в этой версии"),
    engine.REFUSED: QT_TRANSLATE_NOOP("ViewAdjustments", "не применяется. {}"),
    engine.REPLACED: QT_TRANSLATE_NOOP("ViewAdjustments", "действует другая настройка этого элемента"),
    engine.OFF: QT_TRANSLATE_NOOP("ViewAdjustments", "возвращено"),
}


def _translated(source: str) -> str:
    return QCoreApplication.translate("ViewAdjustments", source) if source else ""


def window_title(kind: str) -> str:
    return _translated(_WINDOWS.get(kind, kind))


def reason_text(code: str) -> str:
    return _translated(_REASONS[code])


def operation_text(record: dict) -> str:
    # A name given by a person may itself hold braces, so it is only ever an argument.
    return _translated(_OPERATIONS[record["operation"]]).format(record["value"])


def state_text(row) -> str:
    return _translated(_STATES[row.state]).format(reason_text(row.reason) if row.state == engine.REFUSED else "")


def source_text(row) -> str:
    if row.number is None:
        return QCoreApplication.translate("ViewAdjustments", "ваша настройка")
    return QCoreApplication.translate("ViewAdjustments", "от разработчика, запрос № {}").format(row.number)
