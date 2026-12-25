"""Real managers merge independent revisions under the central owner lock."""

import copy
import json
from unittest.mock import Mock

import pytest

from settings_core.stores import set_nested
from settings_modules.change_history import get_settings_history, settings_change
from settings_modules.settings_manager import SettingsManager


def managers(tmp_path):
    path = tmp_path / "settings.json"
    first = SettingsManager(str(path))
    assert first.set_setting("language", "en_US")
    return first, SettingsManager(str(path)), path


def disk(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_explicit_setter_preserves_foreign_edits_and_records_only_real_change(tmp_path):
    first, second, path = managers(tmp_path)
    assert first.set_setting("language", "zh_CN")
    with settings_change("user", label="Change theme") as attribution:
        assert second.set_setting("ui.theme", "dark")
    assert disk(path)["language"] == "zh_CN"
    assert disk(path)["ui"]["theme"] == "dark"
    assert second.get_all_settings() == second._last_saved_snapshot == disk(path)
    assert not second.is_dirty()
    row = next(row for row in get_settings_history(second).list_changes()
               if row["id"] == attribution.operation_id)
    assert [change["key"] for change in row["changes"]] == ["ui.theme"]
    assert row["persisted"] is True


def test_explicit_latest_intent_wins_its_own_key(tmp_path):
    first, second, path = managers(tmp_path)
    assert first.set_setting("language", "zh_CN")
    assert second.set_setting("language", "ru_RU")
    assert disk(path)["language"] == second.get_setting("language") == "ru_RU"


@pytest.mark.parametrize("writer", ["update", "snapshot"])
def test_batch_and_full_save_preserve_independent_foreign_revision(tmp_path, writer):
    first, second, path = managers(tmp_path)
    assert first.set_setting("language", "zh_CN")
    if writer == "update":
        assert second.update_settings({"ui": {"theme": "dark"}})
    else:
        snapshot = second.get_all_settings()
        snapshot["ui"]["theme"] = "dark"
        assert second.save_settings(snapshot)
    assert disk(path)["language"] == "zh_CN"
    assert disk(path)["ui"]["theme"] == "dark"
    assert second.get_all_settings() == second._last_saved_snapshot == disk(path)


@pytest.mark.parametrize("writer", ["update", "snapshot"])
def test_batch_and_full_save_reject_overlapping_revision_without_rebasing(tmp_path, writer):
    first, second, path = managers(tmp_path)
    baseline = copy.deepcopy(second._last_saved_snapshot)
    assert first.set_setting("language", "zh_CN")
    if writer == "update":
        assert second.update_settings({"language": "ru_RU"}) is False
    else:
        snapshot = second.get_all_settings()
        snapshot["language"] = "ru_RU"
        assert second.save_settings(snapshot) is False
    assert disk(path)["language"] == "zh_CN"
    assert second.get_setting("language") == "ru_RU"
    assert second._last_saved_snapshot == baseline
    assert second.is_dirty()


def test_registered_dictionary_is_one_conflict_unit(tmp_path):
    first, second, path = managers(tmp_path)
    key = "codex_agent.account_profile"
    initial = second.get_setting(key)
    assert first.set_setting(key, {"mode": "existing", "home": ""})
    local = dict(initial, home=str(tmp_path / "local-home"))
    set_nested(second.settings, key, local)
    assert second.save_settings() is False
    assert disk(path)["codex_agent"]["account_profile"] == {"mode": "existing", "home": ""}
    assert second.get_setting(key) == local
    # Choosing this dictionary explicitly is a new intent and can replace it.
    assert second.set_setting(key, local) is True
    assert disk(path)["codex_agent"]["account_profile"] == local


def test_retry_preserves_pending_local_edit_and_unrelated_foreign_edit(tmp_path, monkeypatch):
    first, second, path = managers(tmp_path)
    store = second._settings_service.store.store
    original_save = store.save
    monkeypatch.setattr(store, "save", Mock(side_effect=OSError("disk unavailable")))
    assert second.set_setting("ui.theme", "dark") is False
    assert second.is_dirty()
    monkeypatch.setattr(store, "save", original_save)
    assert first.set_setting("language", "zh_CN")
    assert second.set_setting("general.simplified_mode", True)
    persisted = disk(path)
    assert persisted["ui"]["theme"] == "dark"
    assert persisted["language"] == "zh_CN"
    assert persisted["general"]["simplified_mode"] is True
    assert second.get_all_settings() == second._last_saved_snapshot == persisted


def test_explicit_unrelated_key_cannot_erase_or_rebase_pending_conflict(tmp_path, monkeypatch):
    first, second, path = managers(tmp_path)
    store = second._settings_service.store.store
    baseline = copy.deepcopy(second._last_saved_snapshot)
    original_save = store.save
    monkeypatch.setattr(store, "save", Mock(side_effect=OSError("disk unavailable")))
    assert second.set_setting("language", "ru_RU") is False
    monkeypatch.setattr(store, "save", original_save)
    assert first.set_setting("language", "zh_CN")
    before = path.read_bytes()
    assert second.set_setting("ui.theme", "dark") is False
    assert path.read_bytes() == before
    assert second.get_setting("language") == "ru_RU"
    assert second.get_setting("ui.theme") == "dark"
    assert second._last_saved_snapshot == baseline
    # An explicit decision for the conflicting key permits the retry.
    assert second.set_setting("language", "ru_RU") is True
    assert disk(path)["language"] == "ru_RU"
    assert disk(path)["ui"]["theme"] == "dark"


def test_invalid_registered_batch_never_partially_activates_or_persists(tmp_path):
    first, _, path = managers(tmp_path)
    before = first.get_all_settings()
    assert first.update_settings({"language": "zh_CN", "codex_agent": {
        "permission_mode": "invalid",
    }}) is False
    assert first.get_all_settings() == before == disk(path)


@pytest.mark.parametrize("writer", ["update", "snapshot"])
def test_boolean_cannot_impersonate_unchanged_integer_in_a_valid_batch(tmp_path, writer):
    first, _, path = managers(tmp_path)
    assert first.set_setting("main.recognition_mode", 0)
    before = first.get_all_settings()
    if writer == "update":
        accepted = first.update_settings({
            "language": "zh_CN", "main": {"recognition_mode": False},
        })
    else:
        candidate = copy.deepcopy(before)
        candidate["language"] = "zh_CN"
        candidate["main"]["recognition_mode"] = False
        accepted = first.save_settings(candidate)
    assert accepted is False
    assert first.get_all_settings() == before == disk(path)
    assert type(first.settings["main"]["recognition_mode"]) is int


@pytest.mark.parametrize("before,after", [({"value": False}, {"value": 0}), ([False], [0])])
def test_nested_scalar_type_changes_are_not_lost_during_revision_merge(tmp_path, before, after):
    first, _, path = managers(tmp_path)
    assert first.set_setting("custom.options", before)
    second = SettingsManager(str(path))
    assert first.set_setting("language", "zh_CN")
    set_nested(second.settings, "custom.options", after)
    assert second.is_dirty()
    assert second.save_settings()
    value = disk(path)["custom"]["options"]
    assert type(value["value"] if isinstance(value, dict) else value[0]) is int
    assert disk(path)["language"] == "zh_CN"


def test_independent_new_fields_in_one_previously_absent_namespace_merge(tmp_path):
    first, second, path = managers(tmp_path)
    assert first.set_setting("custom.foreign", 1)
    assert second.update_settings({"custom": {"local": 2}})
    assert disk(path)["custom"] == {"foreign": 1, "local": 2}


def fail_local_edit(manager, monkeypatch, key, value):
    with monkeypatch.context() as patch:
        patch.setattr(manager._settings_service.store.store, "save",
                      Mock(side_effect=OSError("disk unavailable")))
        assert manager.set_setting(key, value) is False


def test_implicit_reload_preserves_local_intent_without_publishing_it(tmp_path, monkeypatch):
    first, second, path = managers(tmp_path)
    fail_local_edit(second, monkeypatch, "ui.theme", "dark")
    assert first.set_setting("language", "zh_CN")
    before = path.read_bytes()
    assert second.reload_if_changed() is True
    assert path.read_bytes() == before
    assert second.get_setting("ui.theme") == "dark"
    assert second.get_setting("language") == "zh_CN"
    assert second._last_saved_snapshot == disk(path)
    assert second.is_dirty()
    assert second.save_settings() is True
    assert disk(path)["ui"]["theme"] == "dark"
    assert disk(path)["language"] == "zh_CN"


def test_implicit_reload_conflict_retains_local_values_and_original_baseline(tmp_path, monkeypatch):
    first, second, path = managers(tmp_path)
    fail_local_edit(second, monkeypatch, "language", "ru_RU")
    original = second.get_all_settings()
    baseline = copy.deepcopy(second._last_saved_snapshot)
    assert first.set_setting("language", "zh_CN")
    before = path.read_bytes()
    assert second.reload_if_changed() is False
    assert second.get_all_settings() == original
    assert second._last_saved_snapshot == baseline
    assert path.read_bytes() == before
    assert second.set_setting("language", "ru_RU") is True


@pytest.mark.parametrize("overlap", [False, True])
def test_dirty_reload_can_recover_readability_without_discarding_or_rebasing_conflict(
    tmp_path, monkeypatch, overlap,
):
    _, manager, path = managers(tmp_path)
    key, value = ("language", "ru_RU") if overlap else ("ui.theme", "dark")
    fail_local_edit(manager, monkeypatch, key, value)
    original = manager.get_all_settings()
    baseline = copy.deepcopy(manager._last_saved_snapshot)
    repaired = disk(path)
    repaired["language"] = "zh_CN"
    path.write_text("{ broken json", encoding="utf-8")
    assert manager.reload_if_changed() is False
    assert manager._settings_service.load_error is not None
    path.write_text(json.dumps(repaired), encoding="utf-8")
    before = path.read_bytes()
    assert manager.reload_if_changed() is (not overlap)
    assert path.read_bytes() == before
    assert manager._settings_service.load_error is None
    assert manager.get_setting(key) == value
    if overlap:
        assert manager.get_all_settings() == original
        assert manager._last_saved_snapshot == baseline
        assert manager.set_setting(key, value) is True
    else:
        assert manager._last_saved_snapshot == repaired
        assert manager.get_setting("language") == "zh_CN"
        assert manager.save_settings() is True
