"""Selector command metadata, without constructing a window or controller."""

from PySide6.QtCore import QCoreApplication
from ui_common.shortcut_service import ShortcutDefinition
from screen_selector.selector.application.creation_tools import CREATION_INTENT_CATALOG
from .panel_components.catalog import (
    EDIT_TOOL_MODES,
    SHAPE_MODE_BY_SHAPE,
    TOOL_MODE_CATALOG,
)


def intent_labels():
    return {
        "element": QCoreApplication.translate("ToolsPanel", "Элемент"),
        "selection_area": QCoreApplication.translate("ToolsPanel", "Область-контейнер"),
        "dataset_area": QCoreApplication.translate("ToolsPanel", "Область → датасет"),
        "roi_dataset_area": QCoreApplication.translate(
            "ToolsPanel", "Область → обработка → датасет"
        ),
        "feature_pixel": QCoreApplication.translate("ToolsPanel", "Признак · Пиксель"),
        "feature_region": QCoreApplication.translate("ToolsPanel", "Признак · Область"),
        "feature_pattern": QCoreApplication.translate("ToolsPanel", "Признак · Шаблон"),
        "feature_region_grid": QCoreApplication.translate(
            "ToolsPanel", "Признак · Сетка"
        ),
        "feature_target": QCoreApplication.translate("ToolsPanel", "Целевая точка"),
    }


# Window actions have exactly one existing Qt target. Canvas commands below
# use the input owner instead; display text must never register a second key.
WINDOW_COMMANDS = (
    ("selector.panels.tools", "Ctrl+T", "_selector_tools_dock_action"),
    ("selector.panels.info", "Ctrl+I", "_selector_info_dock_action"),
    ("selector.panels.capture", "Ctrl+Shift+C", "_selector_capture_dock_action"),
    ("selector.magnifier.toggle", "Ctrl+M", "magnifier_action"),
    ("selector.fullscreen.toggle", "F11", "fullscreen_action"),
    ("project.quick_save", "Ctrl+S", "_selector_save_project_action"),
    # No default key: Ctrl+Shift+S is one slip away from the global snip on Ctrl+Alt+S.
    ("project.save_settings", "", "_selector_save_settings_action"),
    ("project.manager.open", "Ctrl+O", "_selector_load_project_action"),
)


def definitions():
    modes = {item.mode: item for item in TOOL_MODE_CATALOG}
    return (
        *(
            ShortcutDefinition(
                f"canvas.intent.{item.intent.value}", f"Alt+{i}", ("selector.canvas",)
            )
            for i, item in enumerate(CREATION_INTENT_CATALOG, 1)
        ),
        *(
            ShortcutDefinition(
                f"canvas.tool.{mode}", modes[mode].shortcut, ("selector.canvas",)
            )
            for mode in EDIT_TOOL_MODES
        ),
        *(
            ShortcutDefinition(
                f"canvas.shape.{shape}", modes[mode].shortcut, ("selector.canvas",)
            )
            for shape, mode in SHAPE_MODE_BY_SHAPE.items()
        ),
        ShortcutDefinition("canvas.palette.open", "Q", ("selector.canvas",)),
        ShortcutDefinition("canvas.tool.previous", "Shift+Q", ("selector.canvas",)),
        ShortcutDefinition("canvas.agent.voice_task", "A", ("selector.canvas",)),
        *(
            ShortcutDefinition(key, default, ("selector",))
            for key, default, _attr in WINDOW_COMMANDS
        ),
        ShortcutDefinition("selector.agent.open", "Ctrl+Shift+A", ("selector",)),
    )


def command_labels():
    return {
        **{f"canvas.intent.{key}": label for key, label in intent_labels().items()},
        "canvas.tool.select": QCoreApplication.translate(
            "SelectorShortcuts", "Выбор объектов"
        ),
        "canvas.tool.universal": QCoreApplication.translate(
            "SelectorShortcuts", "Универсальный инструмент"
        ),
        "canvas.tool.move": QCoreApplication.translate(
            "SelectorShortcuts", "Перемещение"
        ),
        "canvas.tool.resize": QCoreApplication.translate(
            "SelectorShortcuts", "Изменение размера"
        ),
        "canvas.tool.relation": QCoreApplication.translate(
            "SelectorShortcuts", "Создание связи"
        ),
        "canvas.tool.navigate": QCoreApplication.translate(
            "SelectorShortcuts", "Перемещение холста"
        ),
        "canvas.shape.rect": QCoreApplication.translate(
            "SelectorShortcuts", "Прямоугольник"
        ),
        "canvas.shape.ellipse": QCoreApplication.translate(
            "SelectorShortcuts", "Эллипс"
        ),
        "canvas.shape.polygon": QCoreApplication.translate(
            "SelectorShortcuts", "Полигон"
        ),
        "canvas.shape.path": QCoreApplication.translate(
            "SelectorShortcuts", "Свободный контур"
        ),
        "canvas.shape.magnetic_path": QCoreApplication.translate(
            "SelectorShortcuts", "Магнитный контур"
        ),
        "canvas.palette.open": QCoreApplication.translate(
            "SelectorShortcuts", "Открыть палитру"
        ),
        "canvas.tool.previous": QCoreApplication.translate(
            "SelectorShortcuts", "Предыдущий инструмент"
        ),
        "canvas.agent.voice_task": QCoreApplication.translate(
            "SelectorShortcuts", "Диктовать задачу агенту"
        ),
        "selector.panels.tools": QCoreApplication.translate(
            "SelectorShortcuts", "Панель инструментов"
        ),
        "selector.panels.info": QCoreApplication.translate(
            "SelectorShortcuts", "Информационная панель"
        ),
        "selector.panels.capture": QCoreApplication.translate(
            "SelectorShortcuts", "Панель захвата"
        ),
        "selector.magnifier.toggle": QCoreApplication.translate(
            "SelectorShortcuts", "Лупа"
        ),
        "selector.fullscreen.toggle": QCoreApplication.translate(
            "SelectorShortcuts", "Полный экран"
        ),
        "selector.agent.open": QCoreApplication.translate(
            "SelectorShortcuts", "Окно «Агенты»"
        ),
        "project.quick_save": QCoreApplication.translate(
            "SelectorShortcuts", "Сохранить проект"
        ),
        "project.save_settings": QCoreApplication.translate(
            "SelectorShortcuts", "Настройки сохранения"
        ),
        "project.manager.open": QCoreApplication.translate(
            "SelectorShortcuts", "Менеджер проектов"
        ),
    }


def reserved_definitions():
    # These owners still use their own dispatch. Reservations cover their real
    # overlapping scopes, including the OS backend (which receives local keys).
    fixed = (
        "Del",
        "Backspace",
        "Esc",
        "Return",
        "Enter",
        "Tab",
        "Backtab",
        "Space",
        "[",
        "]",
        "G",
        "+",
        "-",
        "Left",
        "Right",
        "Up",
        "Down",
        "C",
        "Shift+Left",
        "Shift+Right",
        "Shift+Up",
        "Shift+Down",
        "Ctrl+Left",
        "Ctrl+Right",
        "Ctrl+Up",
        "Ctrl+Down",
        "Ctrl+Shift+Left",
        "Ctrl+Shift+Right",
        "Ctrl+Shift+Up",
        "Ctrl+Shift+Down",
        "Ctrl+C",
        "Ctrl+V",
        "Ctrl+X",
        "Ctrl+A",
        "Ctrl+Z",
        "Ctrl+Y",
        "Ctrl+Shift+Z",
        "Ctrl+D",
        "Alt+Return",
        "F7",
        "F5",
        "F6",
        "Shift+F6",
        "Ctrl+Insert",
        "Shift+Insert",
        "Ctrl+=",
        "Ctrl+-",
        "Ctrl+0",
        "Ctrl+Shift+Q",
        *(str(i) for i in range(1, 7)),
    )
    gestures = {
        "G",
        "+",
        "-",
        "Del",
        "Backspace",
        "Esc",
        "Return",
        "Enter",
        "Tab",
        "Backtab",
        "Space",
        "[",
        "]",
        "Left",
        "Right",
        "Up",
        "Down",
    }
    return tuple(
        ShortcutDefinition(
            f"reserved.{key}", key, ("selector",), any_modifiers=key in gestures
        )
        for key in fixed
    ) + tuple(
        # The stop of all agents has no other keys: the emergency observer listens to these ones.
        ShortcutDefinition(f"reserved.{key}", key, ("application",))
        for key in ("Ctrl+Alt+Pause", "Ctrl+Alt+Cancel")
    )
