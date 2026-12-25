"""Manual directory applies on the next save and never replaces a named project."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt

from screen_selector.selector.application import project_save_flow_service as save_flow
from screen_selector.selector.application.save_profile_service import get_default_save_profile
from screen_selector.settings_schema import get_screen_selector_provider
from settings_core import SettingsValidationError
from settings_modules.applicators.files import FileSettingsApplicator
from settings_modules.tabs.file_settings_tab import FileSettingsTab


def _settings(values):
    manager = Mock()
    manager.get_setting.side_effect = lambda key, default=None, **_kw: values.get(key, default)
    return manager


def test_initial_save_directory_is_read_again_for_next_manual_save(tmp_path, monkeypatch):
    values = {"files.initial_save_dir": str(tmp_path / "first")}
    window = SimpleNamespace(settings_manager=_settings(values), canvas_controller=SimpleNamespace(current_project_file_path=None, current_project_name="project"))
    handler = SimpleNamespace(main_window_ref=window)
    monkeypatch.setattr(save_flow, "get_project_name_from_user", lambda *_args, **_kwargs: "named")
    kwargs = dict(default_project_dir=str(tmp_path / "fallback"), default_project_name="project")
    first = save_flow._resolve_save_location_for_profile(handler, get_default_save_profile(), **kwargs)
    assert first[0] == str(tmp_path / "first" / "named")
    values["files.initial_save_dir"] = str(tmp_path / "second")
    second = save_flow._resolve_save_location_for_profile(handler, get_default_save_profile(), **kwargs)
    assert second[0] == str(tmp_path / "second" / "named")
    values["files.initial_save_dir"] = ""
    third = save_flow._resolve_save_location_for_profile(handler, get_default_save_profile(), **kwargs)
    assert third[0] == str(tmp_path / "fallback" / "named")
    assert not (tmp_path / "first").exists()  # Selection itself creates no folder.


def test_existing_named_project_keeps_its_location(tmp_path):
    project = tmp_path / "existing" / "project.json"
    project.parent.mkdir()
    project.write_text("{}", encoding="utf-8")
    window = SimpleNamespace(settings_manager=_settings({"files.initial_save_dir": str(tmp_path / "other")}), canvas_controller=SimpleNamespace(
        current_project_file_path=str(project), current_project_name="project",
        data_manager=SimpleNamespace(get_auto_save_filepath=lambda: str(tmp_path / "autosave" / "autosave_session.json"))))
    result = save_flow._resolve_save_location_for_profile(SimpleNamespace(main_window_ref=window), get_default_save_profile(), default_project_dir=str(tmp_path / "fallback"), default_project_name="project")
    assert result == (str(project.parent), "project", str(project))


def test_empty_preference_uses_project_service_default(tmp_path, monkeypatch):
    monkeypatch.setattr("utils.app_paths.get_runtime_file", lambda: tmp_path)
    applicator = FileSettingsApplicator(_settings({}))
    assert applicator.initial_save_directory() == str(tmp_path / "projects")


def test_initial_folder_provider_accepts_empty_and_rejects_relative():
    spec = next(spec for spec in get_screen_selector_provider().specs if spec.key == "files.initial_save_dir")
    assert spec.default_value() == ""
    with pytest.raises(SettingsValidationError):
        spec.validate("relative/folder")


def test_folder_widget_load_is_read_only_and_clear_is_explicit(qtbot, tmp_path):
    values = {"files.initial_save_dir": str(tmp_path / "manual")}
    settings = _settings(values)
    page = FileSettingsTab(settings)
    qtbot.addWidget(page)
    writes = []
    page.settings_changed.connect(writes.append)
    page._load_settings()
    assert writes == []
    assert page.initial_save_dir_edit.text() == values["files.initial_save_dir"]
    page.initial_save_dir_edit.setText("relative")
    page._on_settings_changed()
    assert writes == []
    assert page.initial_save_dir_error.text()
    page.initial_save_dir_clear.click()
    assert writes[-1]["files"]["initial_save_dir"] == ""
    settings.update_settings.assert_not_called()


def test_open_folder_failure_stays_in_file_page(qtbot, tmp_path, monkeypatch):
    directory = tmp_path / "manual"
    directory.mkdir()
    page = FileSettingsTab(_settings({"files.initial_save_dir": str(directory)}))
    qtbot.addWidget(page)
    monkeypatch.setattr("settings_modules.tabs.file_settings_tab.QDesktopServices.openUrl", lambda _url: False)
    page.initial_save_dir_open.click()
    assert "Не удалось открыть папку" in page.initial_save_dir_error.text()
    assert page.initial_save_dir_error.textFormat() == Qt.TextFormat.PlainText
