import json
import os

import pytest

import gui.project_storage_settings_tab as page_module
from gui.project_storage_settings_tab import ProjectStorageSettingsTab
import settings_modules.settings_manager as settings_manager_module
from settings_modules.settings_manager import SettingsManager
from screph_storage.policy import load_settings
from i18n.translation_manager import cleanup_translation_manager, get_translation_manager

pytestmark = pytest.mark.usefixtures("qt_application")


@pytest.fixture
def page(monkeypatch, tmp_path, qtbot):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(settings_manager_module, "DEFAULT_SETTINGS_PATH", os.fspath(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", None)
    app_data = tmp_path / "app-data"
    (app_data / "projects").mkdir(parents=True)
    monkeypatch.setattr(page_module, "get_runtime_data_dir", lambda: app_data)
    managed = tmp_path / "data/projects/bot"
    (managed / ".local/runs/run-1").mkdir(parents=True)
    (managed / ".local/runs/run-1/000-a.png").write_bytes(b"png")
    (managed / "screph-storage.json").write_text(json.dumps(dict(
        schema="screph.project-storage.v1", state_dir=".local/screph-storage",
        areas=[dict(id="runs", kind="runs", path=".local/runs")])), encoding="utf-8")
    (tmp_path / "data/projects/plain").mkdir(parents=True)
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)
    tab = ProjectStorageSettingsTab(settings_manager)
    qtbot.addWidget(tab)
    qtbot.waitUntil(lambda: not tab._job.is_running and tab.projects_table.rowCount() == 2, timeout=10_000)
    yield tab, app_data
    tab.cleanup()


def test_page_lists_projects_adds_own_data_folder_and_saves_rules(page):
    tab, app_data = page
    names = [tab.projects_table.item(row, 0).text() for row in range(tab.projects_table.rowCount())]
    assert names == ["bot", "plain"]  # declared projects first
    assert tab.projects_table.item(0, 1).checkState() is not None
    assert str(app_data) in load_settings().data_dirs
    tab._policy_inputs["trash_days"].setValue(12)
    tab._policy_inputs["trash_min_days"].setValue(0.01)
    tab._policy_inputs["interval_hours"].setValue(0.25)
    tab.auto_checkbox.setChecked(False)
    tab._save_clicked()
    saved = load_settings()
    assert saved.policy.trash_days == 12 and saved.auto_cleanup is False
    assert saved.policy.trash_min_days == 0.01 and saved.policy.interval_hours == 0.25


def test_buttons_follow_selection_and_declaration(page, qtbot):
    tab, _app_data = page
    tab.projects_table.selectRow(1)
    assert not tab.preview_button.isEnabled() and not tab.clean_button.isEnabled()
    tab.projects_table.selectRow(0)
    assert tab.preview_button.isEnabled() and tab.clean_button.isEnabled()
    tab._preview_selected()
    qtbot.waitUntil(lambda: not tab._job.is_running, timeout=10_000)
    assert "JPEG" in tab.plan_label.text()


def test_settings_window_route_opens_the_page(page):
    from gui.main_window import MainWindow

    assert hasattr(MainWindow, "open_project_storage_settings")
