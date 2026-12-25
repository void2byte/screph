"""Finite presentation gestures and widget identities; never application input."""
from copy import deepcopy
from math import isfinite
import re
from screph_character.action_catalog import EDITOR_ACTIONS, TARGET_ACTIONS


def number(value, name, low=0., high=3600.):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not low <= value <= high:
        raise ValueError(f"Недопустимое значение жеста: {name}")
    return float(value)


def _identity(value, *, indexed=False):
    fields = {"class", "name", "index"} if indexed else {"class", "name"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("Недопустимая цель жеста")
    if any(not isinstance(value[key], str) or len(value[key]) > 160
           or any(ord(char) < 32 for char in value[key]) for key in ("class", "name")):
        raise ValueError("Недопустимое имя цели жеста")
    if not value["class"]:
        raise ValueError("Не задан класс цели жеста")
    if indexed and (type(value["index"]) is not int or not 0 <= value["index"] <= 4096):
        raise ValueError("Недопустимый индекс цели жеста")
    return dict(value)


def validate_target(value):
    if not isinstance(value, dict) or set(value) != {"host", "path"}:
        raise ValueError("Недопустимая цель зума")
    if not isinstance(value["path"], list) or not 1 <= len(value["path"]) <= 32:
        raise ValueError("Недопустимый путь элемента")
    return {"host": _identity(value["host"]), "path": [_identity(part, indexed=True) for part in value["path"]]}


def validate_gesture(value):
    if (not isinstance(value, dict) or not isinstance(value.get("kind"), str)
            or value["kind"] not in {"cursor", "character", "zoom", "focus", "press", "character_action"}):
        raise ValueError("Неизвестный жест демонстрации")
    if value["kind"] == "character_action" and (
            not isinstance(value.get("action"), str) or value["action"] not in EDITOR_ACTIONS):
        raise ValueError("Неизвестное действие персонажа")
    common = {"id", "kind", "at_seconds", "seconds", "host"}
    extra = ({"target", "scale", "hold_seconds"} if value["kind"] == "zoom" else
             {"target"} if value["kind"] in {"focus", "press"} else
             {"action"} if value["kind"] == "character_action" else {"points"})
    fields = common | extra
    if value["kind"] == "character_action" and value.get("action") in TARGET_ACTIONS:
        fields.add("target")
    if set(value) != fields or not isinstance(value["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", value["id"]):
        raise ValueError("Недопустимые поля жеста")
    result = deepcopy(value)
    result["host"] = _identity(value["host"])
    result["at_seconds"] = number(value["at_seconds"], "at_seconds")
    result["seconds"] = number(value["seconds"], "seconds", .1, 30.)
    if value["kind"] in {"zoom", "focus", "press"}:
        result["target"] = validate_target(value["target"])
        if result["target"]["host"] != result["host"]:
            raise ValueError("Цель зума находится в другом окне")
        if value["kind"] == "zoom":
            result["scale"] = number(value["scale"], "scale", 1., 4.)
            result["hold_seconds"] = number(value["hold_seconds"], "hold_seconds", 0., 60.)
    elif value["kind"] == "character_action":
        if value["action"] in TARGET_ACTIONS:
            result["target"] = validate_target(value["target"])
            if result["target"]["host"] != result["host"]:
                raise ValueError("Цель персонажа находится в другом окне")
    else:
        points = value["points"]
        if not isinstance(points, list) or not 2 <= len(points) <= 128:
            raise ValueError("Путь жеста должен содержать от 2 до 128 точек")
        previous = -1.
        for point in points:
            if not isinstance(point, dict) or set(point) != {"t", "x", "y"}:
                raise ValueError("Недопустимая точка жеста")
            for key in ("t", "x", "y"):
                number(point[key], key, 0., 1.)
            if point["t"] < previous:
                raise ValueError("Время точек жеста должно возрастать")
            previous = point["t"]
        if points[0]["t"] != 0 or points[-1]["t"] != 1:
            raise ValueError("Путь должен начинаться в 0 и заканчиваться в 1")
    return result


def validate_gestures(values):
    if not isinstance(values, list) or len(values) > 64:
        raise ValueError("Превышен лимит 64 жестов сцены")
    result = [validate_gesture(value) for value in values]
    if len({value["id"] for value in result}) != len(result):
        raise ValueError("Повторный идентификатор жеста")
    return sorted(result, key=lambda value: value["at_seconds"])


def widget_identity(widget):
    return {"class": widget.metaObject().className(), "name": widget.objectName()}


def widget_target(host, widget):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget
    path, current = [], widget
    while current is not host:
        parent = current.parentWidget()
        if parent is None or len(path) >= 32:
            raise ValueError("Элемент не принадлежит окну демонстрации")
        identity = widget_identity(current)
        siblings = [child for child in parent.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                    if widget_identity(child) == identity]
        path.append({**identity, "index": siblings.index(current)})
        current = parent
    return validate_target({"host": widget_identity(host), "path": list(reversed(path))})


def resolve_target(host, target):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget
    if widget_identity(host) != target["host"]:
        raise ValueError("Окно записанного жеста изменилось")
    current = host
    for part in target["path"]:
        identity = {key: part[key] for key in ("class", "name")}
        matches = [child for child in current.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                   if widget_identity(child) == identity]
        # Repeated rows and result tiles intentionally share object names.
        # widget_target records an index among those exact class/name peers;
        # use it consistently for named and unnamed widgets.
        if part["index"] >= len(matches):
            raise ValueError("Элемент записанного зума отсутствует или неоднозначен")
        current = matches[part["index"]]
    if not current.isVisibleTo(host) or current.visibleRegion().isEmpty():
        raise ValueError("Элемент записанного зума скрыт")
    return current


def interpolate(points, fraction):
    """Time-stamped path interpolation, independent of window size and DPI."""
    for start, end in zip(points, points[1:]):
        if fraction <= end["t"]:
            span = end["t"] - start["t"]
            weight = 1. if span <= 0 else max(0., (fraction - start["t"]) / span)
            return tuple(start[key] + (end[key] - start[key]) * weight for key in ("x", "y"))
    return points[-1]["x"], points[-1]["y"]
