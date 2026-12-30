"""Frequent Canvas commands as icons: one list for every menu of an object and for a small Canvas.

Tools are chosen through the tool panel of the Canvas, the view and the history through their owners.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolButton, QWidget, QWidgetAction

from screen_selector.selector.application.creation_tools import creation_spec_for_mode
from ui_common.icons import themed_icon

TOOLS = {"universal": "universal", "create": "rectangle", "create_feature_region": "star",
         "create_polygon": "polygon", "relation": "hierarchy", "navigate": "hand"}
MENU_COMMANDS = (*TOOLS, "", "fit", "", "undo", "redo")
VIEW_COMMANDS = ("fit", "", "undo", "redo")


@dataclass(frozen=True)
class QuickCommand:
    id: str
    glyph: str
    title: str
    run: Callable[[], object]
    enabled: bool = True
    checked: bool = False
    hint: str = ""


def command_title(name: str) -> str:
    return {
        "universal": QCoreApplication.translate("CanvasQuickCommands", "Выбор, перемещение и создание"),
        "create": QCoreApplication.translate("CanvasQuickCommands", "Нарисовать рамку"),
        "create_feature_region": QCoreApplication.translate("CanvasQuickCommands", "Нарисовать признак"),
        "create_polygon": QCoreApplication.translate("CanvasQuickCommands", "Нарисовать многоугольник"),
        "relation": QCoreApplication.translate("CanvasQuickCommands", "Связать объекты"),
        "navigate": QCoreApplication.translate("CanvasQuickCommands", "Рука: двигать изображение"),
        "fit": QCoreApplication.translate("CanvasQuickCommands", "Показать кадр целиком"),
        "undo": QCoreApplication.translate("CanvasQuickCommands", "Отменить"),
        "redo": QCoreApplication.translate("CanvasQuickCommands", "Повторить"),
    }[name]


def tool_chosen(controller, name: str) -> bool:
    """The universal tool also draws, so the shape it draws is marked beside it."""
    mode = controller.mode.name.lower()
    return mode == name or (mode == "universal" and name.startswith("create")
                            and controller._universal_creation_spec == creation_spec_for_mode(name))


def _choose_tool(panel, name: str) -> None:
    spec = creation_spec_for_mode(name)
    if spec is None:
        panel.activate_mode(name)
    elif panel.select_creation_intent(spec.intent):  # a shape alone would keep what was drawn before
        panel.select_creation_shape(spec.shape)


def move_project_history(window, step: int) -> None:
    """The history of the project, whichever field owns the shared Undo of the window now."""
    router, key = window.undo_router, window.project_undo_service.adapter.key
    (router.move_previous if step < 0 else router.move_next)(key=key)


def quick_command(controller, name: str) -> QuickCommand | None:
    """The command as it stands now; None where this Canvas has no owner for it."""
    window = controller.main_window_logic
    title = command_title(name)
    if name in TOOLS:
        panel = getattr(window, "tools_panel", None)
        if panel is None or panel.mode_descriptor(name) is None:
            return None
        return QuickCommand(name, TOOLS[name], title, lambda: _choose_tool(panel, name),
                            checked=tool_chosen(controller, name))
    if name in ("undo", "redo"):
        history = getattr(window, "project_undo_service", None)
        if history is None or getattr(window, "undo_router", None) is None:
            return None
        back = name == "undo"
        subject = history.undo_text if back else history.redo_text
        return QuickCommand(name, name, title, lambda: move_project_history(window, -1 if back else 1),
                            enabled=bool(history.can_undo if back else history.can_redo),
                            hint=f"{title}: {subject}" if subject else "")
    fit = getattr(window, "fit_zoom", None)
    return QuickCommand(name, name, title, fit) if fit is not None else None


def command_row(parent: QWidget, controller, names: Iterable[str], done: Callable[[], object]) -> QWidget:
    """Buttons in one line; an empty name separates groups."""
    row = QWidget(parent)
    row.setObjectName("canvasQuickCommands")
    layout = QHBoxLayout(row)
    layout.setContentsMargins(6, 3, 6, 3)
    layout.setSpacing(2)
    for name in names:
        if not name:
            line = QFrame(row)
            line.setFrameShape(QFrame.Shape.VLine)
            line.setForegroundRole(line.palette().ColorRole.Mid)
            layout.addWidget(line)
            continue
        command = quick_command(controller, name)
        if command is None:
            continue
        button = QToolButton(row)
        button.setObjectName("canvasQuick_" + name)
        button.setIcon(themed_icon(command.glyph))
        button.setIconSize(QSize(16, 16))
        button.setAutoRaise(True)
        button.setCheckable(name in TOOLS)
        button.setChecked(command.checked)
        button.setEnabled(command.enabled)
        button.setToolTip(command.hint or command.title)
        button.setAccessibleName(command.title)
        button.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        button.clicked.connect(lambda _checked=False, run=command.run: (done(), run()))
        layout.addWidget(button)
    layout.addStretch(1)
    return row


def add_command_row(menu, controller, names: Iterable[str] = MENU_COMMANDS, *, before=None):
    action = QWidgetAction(menu)
    action.setObjectName("canvasQuickCommands")
    action.setDefaultWidget(command_row(menu, controller, names, menu.close))
    if before is None:
        menu.addAction(action)
    else:
        menu.insertAction(before, action)
    return action


__all__ = ["MENU_COMMANDS", "QuickCommand", "TOOLS", "VIEW_COMMANDS", "add_command_row", "command_title",
           "move_project_history", "quick_command", "tool_chosen"]
