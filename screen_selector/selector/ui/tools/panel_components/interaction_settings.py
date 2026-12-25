"""The interaction settings menu shared by View and the panel gear button."""

from PySide6.QtCore import QCoreApplication, QSignalBlocker
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QToolButton

CLICK_CREATE_ACTION = "canvasClickCreateEnabled"
CURSOR_HINTS_ACTION = "canvasCursorHintsEnabled"


def menu_title() -> str:
    # The caption of the gear button that opens this menu, in its context.
    return QCoreApplication.translate("ToolsPanel", "Настройки взаимодействия")


def _click_create_text() -> str:
    return QCoreApplication.translate("ToolsPanel", "Создание кликом (эксперимент)")


def _click_create_tooltip() -> str:
    return QCoreApplication.translate(
        "ToolsPanel",
        "Для универсального инструмента: клик начинает объект выбранной формы, "
        "перетаскивание правит существующий, Alt+клик выбирает. "
        "Остальные инструменты работают как обычно.",
    )


# "CanvasInteractionProfiles" is the catalog key under which the two strings
# below are already translated; it names no feature of the program any more.
def _cursor_hints_text() -> str:
    return QCoreApplication.translate(
        "CanvasInteractionProfiles", "Подсказки у курсора"
    )


def _cursor_hints_tooltip() -> str:
    return QCoreApplication.translate(
        "CanvasInteractionProfiles",
        "Показывать краткие подсказки рядом с указателем на Canvas. "
        "Обычные подсказки интерфейса не меняются.",
    )


def create_interaction_menu(panel, parent):
    """Create the one menu: Canvas parameters and the click-to-create option."""

    menu = QMenu(menu_title(), parent)
    menu.setObjectName("canvasInteractionSettingsMenu")
    menu.setToolTipsVisible(True)
    menu.addMenu(panel.tool_options_menu)
    menu.addSeparator()

    action = QAction(_click_create_text(), menu)
    action.setObjectName(CLICK_CREATE_ACTION)
    action.setCheckable(True)
    action.setToolTip(_click_create_tooltip())

    def sync_action(*_args):
        blocker = QSignalBlocker(action)
        action.setChecked(panel.click_create)
        del blocker

    def choose(enabled: bool):
        # A refused change (a gesture is in progress) leaves the mark as it was.
        panel.set_click_create(enabled)
        sync_action()

    action.triggered.connect(choose)
    panel.click_create_changed.connect(sync_action)
    menu.aboutToShow.connect(sync_action)
    sync_action()
    menu.addAction(action)

    gear = getattr(panel, "interaction_settings_button", None)
    if isinstance(gear, QToolButton):
        gear.setMenu(menu)
        gear.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    return menu


def add_cursor_hints_action(menu, settings_manager):
    """Add the independent, persisted Canvas HUD toggle to the shared menu."""

    from screen_selector.selector.ui.canvas.cursor_hints import (
        CURSOR_HINTS_DEFAULT,
        apply_cursor_hints_to_open_windows,
        read_cursor_hints_enabled,
    )

    action = QAction(_cursor_hints_text(), menu)
    action.setObjectName(CURSOR_HINTS_ACTION)
    action.setCheckable(True)
    action.setToolTip(_cursor_hints_tooltip())

    def sync_action():
        enabled = read_cursor_hints_enabled(settings_manager)
        blocker = QSignalBlocker(action)
        action.setChecked(enabled)
        del blocker

    def save_and_apply(enabled: bool):
        from settings_modules.change_history import user_settings_change

        with user_settings_change(action.text()):
            result = settings_manager.update_settings(
                {"selector": {"canvas": {"cursor_hints_enabled": bool(enabled)}}}
            )
        if result:
            apply_cursor_hints_to_open_windows(bool(enabled))
            return
        active_value = read_cursor_hints_enabled(settings_manager)
        blocker = QSignalBlocker(action)
        action.setChecked(active_value)
        del blocker
        apply_cursor_hints_to_open_windows(active_value)

    action.setChecked(
        read_cursor_hints_enabled(settings_manager)
        if settings_manager is not None
        else CURSOR_HINTS_DEFAULT
    )
    action.triggered.connect(save_and_apply)
    menu.aboutToShow.connect(sync_action)
    menu.addAction(action)
    return action


def retranslate_interaction_menu(menu) -> None:
    menu.setTitle(menu_title())
    for action in menu.actions():
        submenu = action.menu()
        if submenu is not None and submenu.objectName() == "ToolsPanelUniversalMenu":
            submenu.setTitle(QCoreApplication.translate("ToolsPanel", "Параметры Canvas"))
    for name, text, tooltip in (
        (CLICK_CREATE_ACTION, _click_create_text, _click_create_tooltip),
        (CURSOR_HINTS_ACTION, _cursor_hints_text, _cursor_hints_tooltip),
    ):
        action = menu.findChild(QAction, name)
        if action is not None:
            action.setText(text())
            action.setToolTip(tooltip())
