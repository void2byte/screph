"""The interaction settings menu and the click-to-create option of the universal tool."""

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from screen_selector.selector.application.tool_preferences import ToolPreferences, ToolPreset
from screen_selector.selector.ui.tools.panel import ToolsPanel
from screen_selector.selector.ui.tools.panel_components.interaction_settings import (
    CLICK_CREATE_ACTION,
    create_interaction_menu,
    retranslate_interaction_menu,
)


def test_tool_preferences_round_trip_the_option_and_drop_the_old_profile_field():
    state = ToolPreferences(click_create=True, recent=[ToolPreset("navigate")])
    restored = ToolPreferences.from_payload(state.to_payload())
    assert restored.click_create is True
    assert restored.recent[0].mode == "navigate"
    assert "interaction_profile" not in state.to_payload()

    # A file written before the platform sets were removed opens with every tool.
    legacy = ToolPreferences.from_payload(
        {"interaction_profile": "photoshop", "pinned": [{"mode": "universal", "relation_type": "hierarchy"}]}
    )
    assert legacy.click_create is False
    assert legacy.pinned == [ToolPreset("universal", "hierarchy")]
    assert ToolPreferences.from_payload({"click_create": "yes"}).click_create is False


def test_view_menu_and_gear_share_one_menu_without_platform_sets(qtbot, tmp_path):
    from screen_selector.local_state_service import SelectorLocalStateService

    state = SelectorLocalStateService(str(tmp_path / "selector.json"))
    panel = ToolsPanel(local_state_service=state)
    qtbot.addWidget(panel)
    panel._descriptor_allowed_by_app_mode = lambda _descriptor: True
    panel.set_mode("universal")
    window = QMainWindow()
    qtbot.addWidget(window)
    view_menu = window.menuBar().addMenu("Вид")
    menu = create_interaction_menu(panel, window)
    view_menu.addMenu(menu)

    assert panel.interaction_settings_button.objectName() == "canvasInteractionSettings"
    assert panel.interaction_settings_button.menu() is menu
    assert menu.objectName() == "canvasInteractionSettingsMenu"
    assert menu.title() == "Настройки взаимодействия"
    assert view_menu.actions()[-1].menu() is menu
    entries = [
        action.menu().objectName() if action.menu() is not None else action.objectName()
        for action in menu.actions()
        if not action.isSeparator()
    ]
    assert entries == ["ToolsPanelUniversalMenu", CLICK_CREATE_ACTION]
    assert not [
        action for action in menu.findChildren(QAction)
        if action.objectName().startswith("canvasInteractionProfile_")
    ]

    option = menu.findChild(QAction, CLICK_CREATE_ACTION)
    assert option.isCheckable() and not option.isChecked()
    option.trigger()
    assert panel.click_create is True
    assert panel.tool_preferences.click_create is True
    assert option.isChecked()
    # The option belongs to the universal tool and switches no tool by itself.
    assert panel.current_tool_preset().mode == "universal"
    assert all(not button.isHidden() for button in panel.mode_buttons.values())

    retranslate_interaction_menu(menu)
    assert option.text() == "Создание кликом (эксперимент)"

    reopened = ToolsPanel(
        local_state_service=SelectorLocalStateService(str(tmp_path / "selector.json"))
    )
    qtbot.addWidget(reopened)
    assert reopened.click_create is True


def test_option_reaches_the_canvas_owner_first_and_respects_the_guard(qtbot):
    events = []
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel._descriptor_allowed_by_app_mode = lambda _descriptor: True
    panel.set_mode("move")
    panel.tool_activation_guard = lambda: True
    panel.click_create_applier = lambda enabled: events.append(("canvas", enabled)) or True
    panel.click_create_changed.connect(lambda enabled: events.append(("panel", enabled)))
    panel.mode_changed.connect(lambda mode: events.append(("mode", mode)))

    assert panel.set_click_create(True, persist=False)
    assert events == [("canvas", True), ("panel", True)]
    assert panel.click_create is True
    assert panel.tool_preferences.click_create is False
    assert panel.current_tool_preset().mode == "move"

    window = QMainWindow()
    qtbot.addWidget(window)
    menu = create_interaction_menu(panel, window)
    option = menu.findChild(QAction, CLICK_CREATE_ACTION)
    assert option.isChecked()
    events.clear()
    panel.tool_activation_guard = lambda: False
    option.trigger()
    assert events == []
    assert panel.click_create is True
    assert option.isChecked()

    panel.tool_activation_guard = lambda: True
    panel.click_create_applier = lambda _enabled: False
    option.trigger()
    assert panel.click_create is True
    assert option.isChecked()


def test_option_does_not_replace_the_selected_creation_spec(qtbot):
    from screen_selector.selector.application.creation_tools import (
        CreationIntent,
        CreationSpec,
        SHAPE_POLYGON,
    )

    panel = ToolsPanel()
    qtbot.addWidget(panel)
    selected = CreationSpec(CreationIntent.ELEMENT, SHAPE_POLYGON)
    panel._creation_spec = selected
    panel.click_create_applier = lambda _enabled: True

    assert panel.set_click_create(True, persist=False)
    assert panel.current_creation_spec() == selected
