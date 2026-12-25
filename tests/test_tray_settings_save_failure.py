"""Unconfirmed persistence remains visible through load, translation and retry."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt

from tests.test_tray_settings_hydration import tray_page as tray_page


def test_failed_save_preserves_draft_and_read_is_not_receipt(tray_page, monkeypatch):
    page, settings = tray_page.page, tray_page.settings

    def fail(patch):
        tray_page.save(patch)  # Real facade retains the session change after failure.
        return False

    settings.update_settings.side_effect = fail
    page.show_project_name_checkbox.click()
    assert page.show_project_name_checkbox.isChecked()
    assert not page.save_error_label.isHidden()
    with pytest.raises(RuntimeError):
        page.get_config()
    settings.update_settings.reset_mock()
    page.load_config({})
    monkeypatch.setattr(page, "tr", lambda text: "translated: " + text)
    page.retranslate_ui()
    assert page.save_error_label.text().startswith("translated:")
    assert not page.save_error_label.isHidden()
    settings.update_settings.assert_not_called()
    settings.update_settings.side_effect = tray_page.save
    assert page.get_config() == {}
    settings.update_settings.assert_called_once_with({"tray": {"show_project_name": True}})
    assert page.save_error_label.isHidden()


def test_invalid_menu_never_reaches_backend(tray_page):
    page = tray_page.page
    for row in range(page.quick_actions_list.count()):
        page.quick_actions_list.item(row).setCheckState(Qt.CheckState.Checked)
    assert page._error_reason == "validation"
    before = tray_page.settings.update_settings.call_count
    with pytest.raises(RuntimeError):
        page.get_config()
    assert tray_page.settings.update_settings.call_count == before


def test_main_window_save_gate_reports_failure(tray_page):
    from gui.main_window import MainWindow

    page, settings = tray_page.page, tray_page.settings
    settings.update_settings.return_value = False
    settings.update_settings.side_effect = None
    page.show_project_name_checkbox.click()
    owner = SimpleNamespace(settings_manager=settings, status_bar=Mock(), tr=lambda text: text,
        _page_widget_for_attr=lambda attr, *, create=False: page if attr == "tray_app_tab" else None)
    assert MainWindow.save_config(owner) is False
    settings.save_settings.assert_not_called()
    assert page.save_error_label.text() in owner.status_bar.showMessage.call_args.args[0]
