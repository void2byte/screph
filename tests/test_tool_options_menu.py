from PySide6.QtWidgets import QApplication

from screen_selector.selector.ui.tools.panel import ToolsPanel
from screen_selector.selector.ui.tools.panel_components.tool_options import (
    populate_menu,
)


_APP = QApplication.instance() or QApplication([])


def test_tool_options_menu_is_ready_for_gear_submenu_and_panel_is_compact(qtbot):
    panel = ToolsPanel()
    qtbot.addWidget(panel)

    assert panel.tool_options_menu.objectName() == "ToolsPanelUniversalMenu"
    assert not panel.tool_options_menu.isEmpty()
    assert panel.tool_options_menu.actions()[0].objectName() == (
        "ToolsPanelOptionsPlaceholder"
    )
    assert panel.tool_options_menu.title() == "Параметры Canvas"
    assert panel.interaction_settings_button.parent() is panel.modes_header
    assert panel.interaction_settings_button.width() <= 24
    assert panel.interaction_settings_button.icon().name() == "settings"
    assert not panel.interaction_settings_button.icon().pixmap(14, 14).isNull()
    assert panel.findChild(type(panel.interaction_settings_button), "ToolsPanelToolOptions") is None
    assert panel.width() == panel.BTN_WIDTH_L + panel.PANEL_WIDTH_EXTRA


def test_tool_options_refresh_adds_real_settings_and_preserves_menu_when_guarded(
    qtbot,
):
    panel = ToolsPanel()
    qtbot.addWidget(panel)
    panel.canvas_tools_adapter = type(
        "OptionsAdapter",
        (),
        {"populate": lambda self, menu: menu.addAction("Snap to bounds")},
    )()
    panel.tool_activation_guard = lambda: False

    populate_menu(panel, panel.tool_options_menu)

    names = [action.objectName() for action in panel.tool_options_menu.actions()]
    assert "ToolsPanelOptionsGuardHint" in names
    snap_action = next(
        action
        for action in panel.tool_options_menu.actions()
        if action.text() == "Snap to bounds"
    )
    assert not snap_action.isEnabled()
    assert any(
        action.menu() is not None
        and action.menu().objectName() == "UniversalRelationTypeMenu"
        for action in panel.tool_options_menu.actions()
    )
