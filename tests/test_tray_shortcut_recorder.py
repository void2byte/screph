"""Tray displays hotkeys; the common editor alone owns editing and recording."""

from PySide6.QtWidgets import QKeySequenceEdit

from tests.test_tray_settings_hydration import tray_page as tray_page
from tests.test_tray_settings_page import tray_runtime as tray_runtime


def test_tray_has_no_second_shortcut_editor(tray_page, tray_runtime):
    page = tray_page.page
    page.set_runtime(tray_runtime)
    assert page.findChildren(QKeySequenceEdit) == []
    assert "shortcuts.global_enabled" not in page.setting_controls
    assert "shortcuts.bindings" not in page.setting_controls
    assert "Ctrl+Alt+S" in page.hotkey_bindings_label.text()
    page.hotkeys_settings_button.click()
    tray_runtime.show_hotkeys_settings.assert_called_once_with()
    tray_page.settings.update_settings.assert_not_called()
