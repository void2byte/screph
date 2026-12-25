"""Hydration and external projections never publish stale full-page snapshots."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Qt, Signal


@pytest.fixture
def tray_page(qtbot, monkeypatch):
    from gui.tray_app_tab import TrayAppTab
    from gui.tray_settings_view_model import TraySettingsViewModel

    class Translation(QObject):
        language_changed = Signal(str)

    translation = Translation()
    injected = []
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda backend: (injected.append(backend), translation)[1])
    values = deepcopy(TraySettingsViewModel.defaults().values)
    settings = Mock()
    settings.get_setting.side_effect = lambda key, default=None, **_kw: deepcopy(values.get(key, default))

    def save(patch):
        def visit(node, prefix=""):
            for key, value in node.items():
                dotted = prefix + key
                if isinstance(value, dict):
                    visit(value, dotted + ".")
                else:
                    values[dotted] = deepcopy(value)
        visit(patch)
        return True

    settings.update_settings.side_effect = save
    page = TrayAppTab(settings_manager=settings)
    qtbot.addWidget(page)
    assert injected == [settings]
    return SimpleNamespace(page=page, settings=settings, values=values, save=save)


def test_initial_and_repeated_load_do_not_write(tray_page):
    page, settings = tray_page.page, tray_page.settings
    settings.update_settings.assert_not_called()
    tray_page.values.update({"tray.primary_action": "open_settings", "tray.quick_actions": [], "main.startup_surface": "tray"})
    for _ in range(2):
        page.load_config({"TRAY_APP": {"autostart": True}})
        assert page.preference_values() == tray_page.values
        settings.update_settings.assert_not_called()
        assert not any(widget.signalsBlocked() for widget in page.setting_controls.values())
    assert page.get_config() == {}
    settings.update_settings.assert_not_called()


def test_paired_window_close_choice_loads_and_saves(tray_page):
    page, settings = tray_page.page, tray_page.settings
    combo = page.paired_close_combo
    assert combo.currentData() == "ask"
    tray_page.values["main.paired_window_close"] = "single"
    page.load_config({})
    assert combo.currentData() == "single"
    combo.setCurrentIndex(combo.findData("both"))
    settings.update_settings.assert_called_with({"main": {"paired_window_close": "both"}})


def test_user_edit_persists_only_changed_key(tray_page, qtbot):
    page, settings = tray_page.page, tray_page.settings
    page.show()
    qtbot.keyClick(page.status_icon_checkbox, Qt.Key.Key_Space)
    settings.update_settings.assert_called_once_with({"tray": {"status_icon_enabled": False}})
    assert tray_page.values["tray.status_icon_enabled"] is False


def test_addressed_projection_preserves_unrelated_draft(tray_page):
    page = tray_page.page
    from PySide6.QtCore import QSignalBlocker
    with QSignalBlocker(page.primary_action_combo):
        page.primary_action_combo.setCurrentIndex(page.primary_action_combo.findData("open_settings"))
    page.project_preferences({"tray.show_project_name": True})
    assert page.primary_action_combo.currentData() == "open_settings"
    assert page.show_project_name_checkbox.isChecked()
    tray_page.settings.update_settings.assert_not_called()


def test_stale_draft_cannot_overwrite_external_change(tray_page):
    page = tray_page.page
    from PySide6.QtCore import QSignalBlocker
    with QSignalBlocker(page.startup_surface_combo):
        page.startup_surface_combo.setCurrentIndex(page.startup_surface_combo.findData("tray"))
    tray_page.values["main.startup_surface"] = "settings"
    page.load_config({})
    assert page.startup_surface_combo.currentData() == "tray"
    with pytest.raises(RuntimeError, match="другом окне"):
        page.get_config()
    tray_page.settings.update_settings.assert_not_called()
    page.discard_button.click()
    assert page.startup_surface_combo.currentData() == "settings"
    assert page.get_config() == {}
