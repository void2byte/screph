"""Injected runtime status, native startup, menu ordering and reset boundaries."""

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMenu

from tests.test_tray_settings_hydration import tray_page as tray_page


@pytest.fixture
def tray_runtime():
    class Runtime(QObject):
        state_changed = Signal()
        preferences_changed = Signal()

    runtime = Runtime()
    runtime.snapshot = {"tray_available": True, "messages_available": True,
        "window_state": "скрыто", "recording_text": "идёт запись", "program_mode": "standard",
        "hotkey_state": "connected", "hotkey_error": "",
        "hotkey_bindings": {"tray.screenshot": {"label": "Снимок экрана", "sequence": "Ctrl+Alt+S"}}}
    runtime.settings_snapshot = lambda: runtime.snapshot
    runtime.login_startup_status = Mock(return_value={"supported": True, "enabled": True, "error": ""})
    runtime.set_login_startup = Mock(return_value={"supported": True, "enabled": True, "error": "access denied"})
    for method in ("apply_preferences", "show_selector_window", "show_hotkeys_settings", "recover_hotkeys", "test_notification", "show_related_settings"):
        setattr(runtime, method, Mock())
    runtime.build_menu_preview = Mock(side_effect=lambda parent: QMenu(parent))
    return runtime


def test_runtime_load_does_not_write_and_state_refresh_preserves_preferences(tray_page, tray_runtime):
    page = tray_page.page
    page.set_runtime(tray_runtime)
    assert page.login_startup_checkbox.isChecked()
    tray_runtime.set_login_startup.assert_not_called()
    tray_runtime.apply_preferences.assert_not_called()
    tray_page.settings.update_settings.assert_not_called()
    assert "скрыто" in page.status_label.text()
    tray_runtime.snapshot.update({"tray_available": False, "messages_available": False, "hotkey_error": "hook failed"})
    tray_runtime.state_changed.emit()
    assert page.recover_hotkeys_button.isEnabled()
    assert not page.test_notification_button.isEnabled()
    assert "hook failed" in page.hotkeys_status_label.text()
    assert page.primary_action_combo.currentData() == "open_workspace"


def test_login_startup_uses_actual_service_state_after_failure(tray_page, tray_runtime):
    page = tray_page.page
    page.set_runtime(tray_runtime)
    page.login_startup_checkbox.click()
    tray_runtime.set_login_startup.assert_called_once_with(False)
    assert page.login_startup_checkbox.isChecked()  # Registration did not change.
    assert "access denied" in page.login_status_label.text()
    tray_page.settings.update_settings.assert_not_called()


def test_quick_action_order_and_menu_reset_are_addressed(tray_page):
    page = tray_page.page
    page.quick_actions_list.setCurrentRow(2)
    page.quick_up_button.click()
    assert tray_page.values["tray.quick_actions"] == ["projects", "agent", "learning"]
    tray_page.settings.update_settings.assert_called_once_with({"tray": {"quick_actions": ["projects", "agent", "learning"]}})
    tray_page.settings.update_settings.reset_mock()
    page.menu_reset_button.click()
    tray_page.settings.update_settings.assert_called_once_with({"tray": {"menu_profile": "compact", "quick_actions": ["projects", "learning", "agent"]}})


def test_page_reset_does_not_touch_shortcuts_login_or_data(tray_page, tray_runtime):
    page = tray_page.page
    page.set_runtime(tray_runtime)
    page.show_project_name_checkbox.click()
    tray_page.settings.update_settings.reset_mock()
    page.reset_button.click()
    payload = tray_page.settings.update_settings.call_args.args[0]
    assert set(payload) == {"tray", "main", "notifications"}
    assert not page.show_project_name_checkbox.isChecked()
    tray_runtime.set_login_startup.assert_not_called()
    assert tray_runtime.apply_preferences.call_count == 2


def test_retranslation_preserves_ids_and_900x650_has_no_horizontal_scroll(tray_page, monkeypatch, qtbot):
    page = tray_page.page
    before = page.preference_values()
    monkeypatch.setattr(page, "tr", lambda text: "Перевод " + text)
    page.retranslate_ui()
    assert page.preference_values() == before
    assert page.primary_action_combo.itemText(0).startswith("Перевод ")
    assert page.preview_button.accessibleName().startswith("Перевод ")
    page.resize(900, 650)
    page.show()
    qtbot.waitExposed(page)
    assert page.scroll.horizontalScrollBar().maximum() == 0
    assert page.scroll.verticalScrollBar().maximum() > 0
    assert all(control.objectName() for control in page.setting_controls.values())


def test_window_help_preserves_controls_status_and_preferences(tray_page, tray_runtime, qtbot, monkeypatch):
    page = tray_page.page
    page.set_runtime(tray_runtime)
    before = page.preference_values()
    page.resize(900, 650)
    page.show()
    qtbot.waitExposed(page)
    info = page.windows_info
    assert info.objectName() == "trayWindowsInfo"
    assert info.accessibleName()
    assert "одиночного и двойного щелчка" in info.popup.browser.toPlainText()
    assert "при следующем запуске" in info.popup.browser.toPlainText()

    info.click()
    assert info.popup.isVisible()
    for widget in (
        page.primary_action_combo, page.middle_action_combo, page.startup_surface_combo,
        page.login_startup_checkbox, page.login_status_label, page.status_label,
    ):
        assert widget.isVisibleTo(page)
    assert "скрыто" in page.status_label.text()
    monkeypatch.setattr(page, "tr", lambda text: "Перевод " + text)
    page.retranslate_ui()
    assert info.popup.isVisible()
    assert info.popup.browser.toPlainText().startswith("Перевод ")
    assert page.preference_values() == before
    tray_page.settings.update_settings.assert_not_called()
    tray_runtime.apply_preferences.assert_not_called()
    tray_runtime.set_login_startup.assert_not_called()
    info.popup.hide()


def test_replacing_runtime_disconnects_old_owner(tray_page, tray_runtime):
    page = tray_page.page
    page.set_runtime(tray_runtime)
    page.set_runtime(None)
    tray_runtime.snapshot["recording_text"] = "stale owner"
    tray_runtime.state_changed.emit()
    assert "stale owner" not in page.status_label.text()
    assert not page.preview_button.isEnabled()


def test_unavailable_action_keeps_preference_and_explains_reason(tray_page, tray_runtime):
    page = tray_page.page
    tray_runtime.snapshot["quick_action_availability"] = {"agent": {"available": False, "reason": "Компонент отключён"}}
    page.set_runtime(tray_runtime)
    item = next(page.quick_actions_list.item(i) for i in range(page.quick_actions_list.count()) if page.quick_actions_list.item(i).data(Qt.ItemDataRole.UserRole) == "agent")
    assert "недоступно" in item.text()
    assert item.toolTip() == "Компонент отключён"
    assert "agent" in page._quick_actions()
    tray_page.settings.update_settings.assert_not_called()
