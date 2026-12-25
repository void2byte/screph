"""Finite offline postprocessors; a custom name never selects a built-in dialect."""

PLATFORMS = ("linuxcnc", "ncstudio", "custom")
CUSTOM_BLOCKER = "Для своей платформы требуется адаптер Code: готовая программа не подготовлена"


def target(platform_id="linuxcnc", custom_name=""):
    if not isinstance(platform_id, str) or platform_id not in PLATFORMS:
        raise ValueError("Неизвестная платформа CNC")
    if not isinstance(custom_name, str) or len(custom_name) > 200 or any(ord(c) < 32 for c in custom_name):
        raise ValueError("Некорректное имя платформы CNC")
    if platform_id != "custom" and custom_name:
        raise ValueError("Имя своей платформы допустимо только для custom")
    return {"platform_id": platform_id, "custom_name": custom_name.strip()}


def validate_target(value):
    if not isinstance(value, dict) or set(value) != {"platform_id", "custom_name"}:
        raise ValueError("Неверный контракт платформы CNC")
    result = target(value["platform_id"], value["custom_name"])
    if result != value:
        raise ValueError("Неверный контракт платформы CNC")
    return result


def export_dialect(value):
    platform_id = validate_target(value)["platform_id"]
    if platform_id == "custom":
        raise ValueError(CUSTOM_BLOCKER)
    return platform_id
