from copy import deepcopy
from types import SimpleNamespace

from PySide6.QtWidgets import QMainWindow

from screen_selector.settings_schema import iter_screen_selector_specs
from screen_selector.selector.ui.canvas.cursor_hints import (
    apply_cursor_hints_to_open_windows,
)
from screen_selector.selector.ui.tools.panel_components.interaction_settings import (
    add_cursor_hints_action,
)
from settings_core import SettingsScope
from settings_modules.selector_settings_dialog import SelectorSettingsDialog
from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab


class _SettingsManager:
    def __init__(self, value=True):
        self.values = {"selector": {"canvas": {"cursor_hints_enabled": value}}}
        self.update_calls = []
        self.update_succeeds = True
        self.update_active_on_failure = False

    def get_setting(self, key, default=None, expected_type=None):
        value = (
            self.values["selector"]["canvas"]["cursor_hints_enabled"]
            if key == "selector.canvas.cursor_hints_enabled"
            else default
        )
        return expected_type(value) if expected_type else value

    def update_settings(self, payload):
        self.update_calls.append(deepcopy(payload))
        if self.update_succeeds or self.update_active_on_failure:
            self.values = deepcopy(payload)
        return self.update_succeeds


def test_cursor_hints_setting_is_user_scoped_and_enabled_by_default():
    specs = {spec.key: spec for spec in iter_screen_selector_specs()}
    spec = specs["selector.canvas.cursor_hints_enabled"]

    assert spec.value_type is bool
    assert spec.default is True
    assert spec.scope == SettingsScope.USER.value


def test_selection_settings_checkbox_round_trips_cursor_hints(qtbot):
    manager = _SettingsManager(False)
    tab = SelectionSettingsTab(manager)
    qtbot.addWidget(tab)

    checkbox = tab.findChild(type(tab.cursor_hints_enabled_checkbox), "selectorCursorHintsEnabled")
    assert checkbox is tab.cursor_hints_enabled_checkbox
    assert not checkbox.isChecked()
    assert "Обычные подсказки интерфейса" in checkbox.toolTip()
    assert tab.get_settings()["selector"]["canvas"]["cursor_hints_enabled"] is False


def test_shared_menu_toggle_persists_and_applies_to_open_canvas_views(qtbot):
    manager = _SettingsManager(True)
    window = QMainWindow()
    qtbot.addWidget(window)
    applications = []
    primary_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    replica_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    pane = SimpleNamespace(canvas_view=replica_view)
    window.canvas_view = primary_view
    window.canvas_workspace = SimpleNamespace(panes=lambda: (pane,))
    second_window = QMainWindow()
    qtbot.addWidget(second_window)
    second_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    second_window.canvas_view = second_view

    menu = window.menuBar().addMenu("Набор взаимодействия")
    action = add_cursor_hints_action(menu, manager)

    assert action.objectName() == "canvasCursorHintsEnabled"
    assert action.isCheckable()
    assert action.isChecked()
    action.trigger()

    assert manager.values["selector"]["canvas"]["cursor_hints_enabled"] is False
    assert applications[-3:] == [False, False, False]
    assert not action.isChecked()
    assert len(manager.update_calls) == 1


def test_menu_open_only_syncs_checked_state_without_write_or_apply(qtbot):
    manager = _SettingsManager(False)
    window = QMainWindow()
    qtbot.addWidget(window)
    applications = []
    window.canvas_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    menu = window.menuBar().addMenu("Набор взаимодействия")
    action = add_cursor_hints_action(menu, manager)
    action.setChecked(True)

    menu.aboutToShow.emit()

    assert not action.isChecked()
    assert manager.update_calls == []
    assert applications == []


def test_rejected_menu_change_restores_active_value_and_view(qtbot):
    manager = _SettingsManager(True)
    manager.update_succeeds = False
    window = QMainWindow()
    qtbot.addWidget(window)
    applications = []
    window.canvas_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    menu = window.menuBar().addMenu("Набор взаимодействия")
    action = add_cursor_hints_action(menu, manager)

    action.trigger()

    assert action.isChecked()
    assert manager.values["selector"]["canvas"]["cursor_hints_enabled"] is True
    assert applications == [True]


def test_failed_persist_applies_manager_value_that_remains_active(qtbot):
    manager = _SettingsManager(True)
    manager.update_succeeds = False
    manager.update_active_on_failure = True
    window = QMainWindow()
    qtbot.addWidget(window)
    applications = []
    window.canvas_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    menu = window.menuBar().addMenu("Набор взаимодействия")
    action = add_cursor_hints_action(menu, manager)

    action.trigger()

    assert not action.isChecked()
    assert manager.values["selector"]["canvas"]["cursor_hints_enabled"] is False
    assert applications == [False]


def test_settings_dialog_edits_do_not_write_or_apply_before_explicit_apply(qtbot):
    manager = _SettingsManager(True)
    manager.update_succeeds = False
    manager.update_active_on_failure = True
    window = QMainWindow()
    qtbot.addWidget(window)
    applications = []
    window.canvas_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    dialog = SimpleNamespace(
        settings_manager=manager,
        active_element_selector=None,
    )

    SelectorSettingsDialog._on_tab_settings_changed(
        dialog,
        {"selector": {"canvas": {"cursor_hints_enabled": False}}},
    )

    assert applications == []
    assert manager.values["selector"]["canvas"]["cursor_hints_enabled"] is True


def test_cursor_hints_apply_updates_every_open_canvas_without_hover_reads(qtbot):
    manager = _SettingsManager(True)
    window = QMainWindow()
    qtbot.addWidget(window)
    applications = []
    window.canvas_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)

    apply_cursor_hints_to_open_windows(False)

    assert applications == [False]
    assert manager.values["selector"]["canvas"]["cursor_hints_enabled"] is True
