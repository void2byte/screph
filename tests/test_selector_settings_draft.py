"""Draft isolation, apply boundary, and editable Selector defaults."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox

from settings_core.stores import get_nested
from settings_modules.selector_settings_draft import SelectorSettingsDraft
from settings_modules.settings_manager import SettingsManager
from settings_modules import selector_settings_dialog as dialog_module
from settings_modules.tabs.ui_settings_tab import UISettingsTab
from screen_selector.autosave_settings import autosave_path_issue, default_selector_autosave_path, selector_autosave_path
from screen_selector.geometry_change_settings import geometry_change_refresh_defaults
from screen_selector.settings_schema import get_screen_selector_provider
from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog


class Reader:
    def __init__(self, values=None):
        self.values = deepcopy(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        return deepcopy(get_nested(self.values, key, default))


def test_direct_nested_writers_are_local_and_share_one_draft():
    source = Reader()
    draft = SelectorSettingsDraft(source)
    draft.capture_controls({"magnifier": {"enabled": False}})
    draft.set_setting("codex_agent.permission_mode", "confirm")
    draft.set_setting("agent_skills.rules", {"example": {"enabled": False}})
    assert source.values == {}
    assert draft.get_setting("codex_agent.permission_mode") == "confirm"
    patch, expected = draft.changes({"magnifier": {"enabled": True}})
    assert patch == {
        "magnifier.enabled": True,
        "codex_agent.permission_mode": "confirm",
        "agent_skills.rules": {"example": {"enabled": False}},
    }
    assert expected["agent_skills.rules"] == {}
    draft.applied({"magnifier": {"enabled": True}}, patch)
    assert draft.changes({"magnifier": {"enabled": True}}) == ({}, {})


def test_unknown_empty_namespace_is_rejected_before_any_draft_write():
    draft = SelectorSettingsDraft(Reader())
    with pytest.raises(KeyError, match="unknown_namespace"):
        draft.update_settings({"magnifier": {"enabled": True}, "unknown_namespace": {}})
    assert draft.get_setting("magnifier.enabled", False) is False


@pytest.fixture
def ui_dialog(qtbot, tmp_path, monkeypatch):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    warnings = []
    monkeypatch.setattr(dialog_module.notifications, "warning", lambda *args: warnings.append(args))
    for name in ("_create_selection_tab", "_create_semantic_selection_tab", "_create_ai_agent_tab", "_create_files_tab"):
        monkeypatch.setattr(dialog_module.SelectorSettingsDialog, name, lambda self: None)
    dialog = dialog_module.SelectorSettingsDialog(manager)
    qtbot.addWidget(dialog)
    dialog.show()
    return SimpleNamespace(dialog=dialog, manager=manager, tab=dialog.settings_tabs[0], warnings=warnings)


@pytest.mark.parametrize("closing", ("cancel", "escape", "close"))
def test_unapplied_edits_leave_disk_and_runtime_unchanged(ui_dialog, qtbot, closing):
    s = ui_dialog
    before = s.manager.get_all_settings()
    disk = open(s.manager.settings_path, "rb").read()
    s.tab.border_spin.setValue(7)
    s.dialog._draft.set_setting("codex_agent.permission_mode", "confirm")
    if closing == "cancel":
        qtbot.mouseClick(s.dialog.button_box.button(QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton)
    elif closing == "escape":
        qtbot.keyClick(s.dialog, Qt.Key.Key_Escape)
    else:
        s.dialog.close()
    assert s.manager.get_all_settings() == before
    assert open(s.manager.settings_path, "rb").read() == disk
    assert not s.warnings


def test_apply_then_cancel_retains_applied_baseline_and_external_edit(ui_dialog):
    s = ui_dialog
    s.tab.border_spin.setValue(7)
    assert s.manager.set_setting("ui.highlight_color", "#112233")
    assert s.dialog.apply_settings()
    assert s.dialog.isVisible()
    assert s.manager.get_setting("ui.highlight_color") == "#112233"
    assert s.manager.get_setting("ui.selection_border_width") == 7
    s.tab.border_spin.setValue(8)
    s.dialog.reject()
    assert s.manager.get_setting("ui.selection_border_width") == 7


def test_overlapping_external_edit_is_reported_and_kept(ui_dialog):
    s = ui_dialog
    s.tab.border_spin.setValue(7)
    assert s.manager.set_setting("ui.selection_border_width", 8)
    assert not s.dialog.apply_settings()
    assert s.manager.get_setting("ui.selection_border_width") == 8
    assert s.tab.border_spin.value() == 7
    assert s.warnings


def test_save_failure_does_not_apply_or_emit_and_retry_succeeds(ui_dialog, monkeypatch):
    s = ui_dialog
    changes = []
    s.dialog.settings_changed.connect(changes.append)
    original = s.manager._persist
    s.tab.border_spin.setValue(7)
    monkeypatch.setattr(s.manager, "_persist", lambda values: (_ for _ in ()).throw(OSError("test save failure")))
    assert not s.dialog.apply_settings()
    assert s.manager.get_setting("ui.selection_border_width") == 2
    assert changes == []
    monkeypatch.setattr(s.manager, "_persist", original)
    assert s.dialog.apply_settings()
    assert changes == [{"ui": {"selection_border_width": 7}}]


@pytest.mark.parametrize("change_again", (False, True))
def test_runtime_failure_keeps_saved_patch_and_retries_current_values(ui_dialog, monkeypatch, change_again):
    s = ui_dialog
    applied, emitted, writes = [], [], []
    s.dialog.active_element_selector = SimpleNamespace(
        apply_magnifier_settings=lambda payload: (_ for _ in ()).throw(RuntimeError("runtime unavailable")),
    )
    original = s.manager._persist
    monkeypatch.setattr(s.manager, "_persist", lambda payload: (writes.append(deepcopy(payload)), original(payload))[-1])
    s.dialog.settings_changed.connect(emitted.append)
    s.tab.enable_magnifier.setChecked(False)
    s.dialog.accept()
    assert s.dialog.isVisible()
    assert s.manager.get_setting("magnifier.enabled") is False
    assert len(writes) == 1
    assert not emitted
    assert "сохранены" in s.warnings[-1][2]
    if change_again:
        s.tab.magnifier_relative_zoom_spin.setValue(5.0)
    else:
        assert s.manager.set_setting("magnifier.relative_zoom", 3.0)
    writes.clear()
    s.dialog.active_element_selector.apply_magnifier_settings = applied.append
    assert s.dialog.apply_settings()
    assert len(writes) == int(change_again)
    assert applied[0]["enabled"] is False
    assert applied[0]["relative_zoom"] == (5.0 if change_again else 3.0)
    assert len(emitted) == 1
    assert not s.dialog._pending_runtime_values


def test_cursor_hints_runtime_failure_has_the_same_retry_boundary(ui_dialog, monkeypatch):
    from screen_selector.selector.ui.canvas import cursor_hints

    s = ui_dialog
    emitted, applied = [], []
    s.dialog.settings_changed.connect(emitted.append)
    s.dialog._draft.set_setting("selector.canvas.cursor_hints_enabled", False)
    monkeypatch.setattr(cursor_hints, "apply_cursor_hints_to_open_windows", lambda value: (_ for _ in ()).throw(RuntimeError("canvas unavailable")))
    assert not s.dialog.apply_settings()
    assert s.manager.get_setting("selector.canvas.cursor_hints_enabled") is False
    assert not emitted
    monkeypatch.setattr(cursor_hints, "apply_cursor_hints_to_open_windows", applied.append)
    monkeypatch.setattr(s.manager, "_persist", lambda payload: pytest.fail("Retry must not save again"))
    assert s.dialog.apply_settings()
    assert applied == [False]
    assert emitted == [{"selector": {"canvas": {"cursor_hints_enabled": False}}}]


def test_invalid_path_blocks_entire_patch_and_reset_restores_owner_default(ui_dialog, tmp_path):
    s = ui_dialog
    s.tab.border_spin.setValue(7)
    s.tab.path_edit.setText("relative/path")
    assert not s.dialog.apply_settings()
    assert s.manager.get_setting("ui.selection_border_width") == 2
    assert s.tab.path_error.text()
    s.tab.reset_path_button.click()
    assert s.tab.path_edit.text() == default_selector_autosave_path()
    target = tmp_path / "new" / "autosave"
    s.tab.path_edit.setText(str(target))
    assert s.dialog.apply_settings()
    assert s.manager.get_setting("ui.auto_save_path") == str(target)
    assert selector_autosave_path(s.manager) == str(target)
    assert not target.exists()


def test_magnifier_can_be_prepared_while_disabled(qtbot):
    tab = UISettingsTab(Reader())
    qtbot.addWidget(tab)
    tab.enable_magnifier.setChecked(False)
    assert tab.magnifier_relative_zoom_spin.isEnabled()
    tab.magnifier_static_zoom_check.setChecked(True)
    assert tab.magnifier_static_zoom_spin.isEnabled()
    assert not tab.magnifier_relative_zoom_spin.isEnabled()
    assert tab.magnifier_help.popup.browser.toPlainText()
    assert tab.magnifier_help.accessibleName()
    assert not tab.magnifier_help.popup.isVisible()


def test_geometry_defaults_roundtrip_and_disabled_impacts(qtbot, tmp_path):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    assert geometry_change_refresh_defaults(manager) == {"cv": True, "video_cv": False, "mode_workspaces": True}
    assert manager.set_setting("selector.geometry_change.refresh_cv", False)
    assert manager.set_setting("selector.geometry_change.reset_video", True)
    restored = SettingsManager(str(tmp_path / "settings.json"))
    dialog = GeometryChangeDialog(
        element_name="area",
        impacts={"cv": True, "video_cv": False, "mode_workspaces": True},
        refresh_defaults=geometry_change_refresh_defaults(restored),
    )
    qtbot.addWidget(dialog)
    assert not dialog.cv_checkbox.isChecked()
    assert not dialog.video_checkbox.isChecked()
    assert not dialog.video_checkbox.isEnabled()
    dialog.accept()
    assert dialog.decision().refresh_targets == ("mode_workspaces",)


def test_geometry_confirmation_is_off_by_default_and_saved_from_the_tab(qtbot, tmp_path):
    from screen_selector.geometry_change_settings import (
        geometry_change_confirmation_enabled,
    )

    manager = SettingsManager(str(tmp_path / "settings.json"))
    assert geometry_change_confirmation_enabled(manager) is False
    tab = UISettingsTab(manager)
    qtbot.addWidget(tab)
    assert not tab.geometry_confirm_check.isChecked()
    assert tab.geometry_cv_check.isChecked() and tab.geometry_modes_check.isChecked()
    assert not tab.geometry_video_check.isChecked()
    published = []
    tab.settings_changed.connect(published.append)
    tab.geometry_confirm_check.setChecked(True)
    assert published[-1]["selector"]["geometry_change"]["confirm"] is True
    assert manager.set_setting("selector.geometry_change.confirm", True)
    restored = SettingsManager(str(tmp_path / "settings.json"))
    assert geometry_change_confirmation_enabled(restored) is True
    reopened = UISettingsTab(restored)
    qtbot.addWidget(reopened)
    assert reopened.geometry_confirm_check.isChecked()


def test_autosave_path_rejects_empty_relative_and_file(tmp_path):
    assert autosave_path_issue("") == "empty"
    assert autosave_path_issue("relative") == "relative"
    target = tmp_path / "file"
    target.write_text("file")
    assert autosave_path_issue(str(target)) == "not_directory"
    assert autosave_path_issue(str(tmp_path / "not-created")) == ""


def test_typing_an_absolute_path_never_probes_the_filesystem(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "exists", lambda self: pytest.fail("Filesystem probe during typing"))
    assert autosave_path_issue(str(tmp_path / "autosave"), check_access=False) == ""
    spec = next(spec for spec in get_screen_selector_provider().specs if spec.key == "ui.auto_save_path")
    assert spec.validate(str(tmp_path / "autosave")) == str(tmp_path / "autosave")
