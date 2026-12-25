import copy
import json
from contextlib import contextmanager

import pytest

from settings_core import SettingsValidationError
from settings_core.stores import set_nested
from settings_modules.settings_manager import SettingsManager, SettingsPatchConflictError


@pytest.fixture
def manager(tmp_path):
    result = SettingsManager(str(tmp_path / "settings.json"))
    assert result.set_setting("language", "en_US")
    return result


def disk(manager):
    with open(manager.settings_path, encoding="utf-8") as handle:
        return json.load(handle)


def test_apply_preserves_unrelated_foreign_and_session_changes(manager):
    expected = manager.get_setting("ui.theme")
    foreign = SettingsManager(manager.settings_path)
    assert foreign.set_setting("language", "zh_CN")
    set_nested(manager.settings, "general.simplified_mode", True)
    assert manager.apply_settings_patch({"ui.theme": "dark"}, {"ui.theme": expected})
    assert manager.get_setting("language") == "zh_CN"
    assert manager.get_setting("general.simplified_mode") is True
    assert manager.get_setting("ui.theme") == "dark"
    assert disk(manager) == manager.get_all_settings()
    assert not manager.is_dirty()


@pytest.mark.parametrize("foreign_process", [False, True])
def test_apply_rejects_overlapping_edit_without_rolling_back(manager, foreign_process):
    expected = manager.get_setting("language")
    owner = SettingsManager(manager.settings_path) if foreign_process else manager
    assert owner.set_setting("language", "zh_CN")
    before = manager.get_all_settings()
    with pytest.raises(SettingsPatchConflictError) as exc:
        manager.apply_settings_patch({"language": "ru_RU"}, {"language": expected})
    assert exc.value.keys == ("language",)
    assert manager.get_all_settings() == before
    assert disk(manager)["language"] == "zh_CN"


def test_apply_validates_entire_patch_before_persist_or_publish(manager):
    before = manager.get_all_settings()
    with pytest.raises(SettingsValidationError):
        manager.apply_settings_patch(
            {"ui.theme": "dark", "codex_agent.permission_mode": "invalid"},
            {"ui.theme": manager.get_setting("ui.theme"),
             "codex_agent.permission_mode": manager.get_setting("codex_agent.permission_mode")},
        )
    assert manager.get_all_settings() == before == disk(manager)


def test_apply_save_failure_preserves_draft_baseline_and_runtime(manager, monkeypatch):
    before = manager.get_all_settings()
    store = manager._settings_service.store.store
    original_save = store.save

    def fail(_):
        raise OSError("simulated read-only settings directory")

    monkeypatch.setattr(store, "save", fail)
    patch, expected = {"ui.theme": "dark"}, {"ui.theme": manager.get_setting("ui.theme")}
    assert manager.apply_settings_patch(patch, expected) is False
    assert manager.get_all_settings() == before == disk(manager)
    assert manager._last_saved_snapshot == before
    monkeypatch.setattr(store, "save", original_save)
    assert manager.apply_settings_patch(patch, expected) is True
    assert manager.get_setting("ui.theme") == "dark"


def test_apply_detects_writer_between_read_and_checked_lock(manager, monkeypatch):
    store = manager._settings_service.store
    original_checked = store.checked_write
    foreign = SettingsManager(manager.settings_path)

    @contextmanager
    def race(snapshot):
        assert foreign.set_setting("language", "zh_CN")
        with original_checked(snapshot):
            yield

    monkeypatch.setattr(store, "checked_write", race)
    with pytest.raises(SettingsPatchConflictError):
        manager.apply_settings_patch({"ui.theme": "dark"},
                                     {"ui.theme": manager.get_setting("ui.theme")})
    assert disk(manager)["language"] == "zh_CN"
    assert disk(manager)["ui"]["theme"] != "dark"


def test_apply_rejects_conflicting_unsaved_session_and_disk_changes(manager):
    foreign = SettingsManager(manager.settings_path)
    assert foreign.set_setting("language", "zh_CN")
    set_nested(manager.settings, "language", "ru_RU")
    before = manager.get_all_settings()
    with pytest.raises(SettingsPatchConflictError) as exc:
        manager.apply_settings_patch({"ui.theme": "dark"},
                                     {"ui.theme": manager.get_setting("ui.theme")})
    assert exc.value.keys == ("language",)
    assert manager.get_all_settings() == before
    assert disk(manager)["language"] == "zh_CN"


def test_apply_compares_missing_registered_key_with_effective_default(manager):
    expected = manager.get_setting("ui.theme")
    del manager.settings["ui"]["theme"]
    assert manager.save_settings()
    assert manager.apply_settings_patch({"ui.theme": "dark"}, {"ui.theme": expected})
    assert manager.get_setting("ui.theme") == "dark"


def test_apply_dict_setting_is_atomic_and_input_is_copied(manager):
    expected = manager.get_setting("codex_agent.account_profile")
    desired = {"mode": "isolated", "home": ""}
    assert manager.apply_settings_patch({"codex_agent.account_profile": desired},
                                       {"codex_agent.account_profile": expected})
    desired["mode"] = "invalid"
    assert manager.get_setting("codex_agent.account_profile")["mode"] == "isolated"
    assert disk(manager)["codex_agent"]["account_profile"]["mode"] == "isolated"


def test_apply_rejects_unknown_key_and_requires_complete_expectations(manager):
    before = copy.deepcopy(manager.settings)
    with pytest.raises(KeyError):
        manager.apply_settings_patch({"unknown.option": True}, {"unknown.option": False})
    # Invalid API shape is a programmer error; it must not save anything.
    with pytest.raises(ValueError):
        manager.apply_settings_patch({"ui.theme": "dark"}, {})
    assert manager.settings == before == disk(manager)


def test_apply_can_repair_invalid_preference_shown_as_provider_default(manager, tmp_path):
    persisted = disk(manager)
    set_nested(persisted, "ui.auto_save_path", "relative/invalid/path")
    with open(manager.settings_path, "w", encoding="utf-8") as handle:
        json.dump(persisted, handle)
    manager = SettingsManager(manager.settings_path)
    expected = manager.get_setting("ui.auto_save_path")
    desired = str(tmp_path / "new-autosave")
    assert manager.apply_settings_patch({"ui.auto_save_path": desired},
                                       {"ui.auto_save_path": expected})
    assert manager.get_setting("ui.auto_save_path") == desired
    assert not (tmp_path / "new-autosave").exists()
