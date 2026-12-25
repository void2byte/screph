"""Selector UI inputs attribute actual isolated persistence to the right actor."""

import json
from types import SimpleNamespace

from PySide6.QtWidgets import QMainWindow, QMenu

from screen_selector.selector.ui.canvas.settings_access import GeometrySettingsAccessor
from screen_selector.selector.ui.tools.panel_components.interaction_settings import add_cursor_hints_action
from screen_selector.selector.ui.tools.panel_components.palette_settings import (
    AUTO_PAN, CURSOR_GUIDES, VOICE_AUTOSTART,
    CanvasPaletteSettingsAdapter, CanvasPaletteSettingsSpoiler,
)
from settings_core.stores import get_nested
from settings_modules.change_history import get_settings_history, settings_change
from settings_modules.settings_manager import SettingsManager


def test_selector_user_inputs_record_manual_history_and_preserve_outer_agent(qtbot, tmp_path):
    path = tmp_path / "settings.json"
    manager = SettingsManager(str(path))
    keys = ("selector.canvas.cursor_hints_enabled", "selection.geometry.auto_pan_enabled",
            "selection.geometry.cursor_guides_enabled", "selection.voice_annotation_autostart_enabled")
    initial = {key: manager.get_setting(key) for key in keys}
    window = QMainWindow()
    qtbot.addWidget(window)
    window.settings_manager = manager
    applications, redraws = [], []
    window.canvas_view = SimpleNamespace(set_cursor_hints_enabled=applications.append)
    window.canvas_controller = SimpleNamespace(
        element_controller=SimpleNamespace(settings_accessor=GeometrySettingsAccessor(manager)),
        update_view=lambda: redraws.append(True),
    )
    menu = QMenu(window)
    action = add_cursor_hints_action(menu, manager)
    spoiler = CanvasPaletteSettingsSpoiler(CanvasPaletteSettingsAdapter(window), window)
    window.setCentralWidget(spoiler)
    history = get_settings_history(manager)
    baseline = len(history.list_changes())
    # Synchronization/opening must not invent user changes.
    menu.aboutToShow.emit()
    spoiler.sync()
    assert len(history.list_changes()) == baseline

    def toggle_inputs():
        action.trigger()
        for key in (AUTO_PAN, CURSOR_GUIDES, VOICE_AUTOSTART):
            spoiler.checks[key].click()

    toggle_inputs()
    manual = history.list_changes("user")
    assert len(manual) == 4
    assert {item["key"] for group in manual for item in group["changes"]} == set(keys)
    assert all(group["persisted"] is True for group in manual)
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert {key: get_nested(disk, key) for key in keys} == {key: not value for key, value in initial.items()}
    with settings_change("agent", session_id="chat", task_id="task", turn_id="turn",
                         action_id="action", model="actual-model", backend="custom", history=history) as origin:
        toggle_inputs()
    agent = history.list_changes("agent")
    assert len(agent) == 1 and agent[0]["id"] == origin.operation_id
    assert agent[0]["metadata"] == {"session_id": "chat", "task_id": "task", "turn_id": "turn",
                                    "action_id": "action", "model": "actual-model", "backend": "custom"}
    assert {item["key"] for item in agent[0]["changes"]} == set(keys)
    assert agent[0]["persisted"] is True
    assert len(history.list_changes("user")) == 4 and not history.list_changes("unknown")
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert {key: get_nested(disk, key) for key in keys} == initial
    assert applications == [not initial[keys[0]], initial[keys[0]]] and len(redraws) == 2
