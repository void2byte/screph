"""Unavailable settings cannot turn an explicit restricted policy into defaults."""

import copy
import json
from unittest.mock import Mock

import pytest

from runtime.agent_hosts.codex.permission_policy import capture_permission_policy
from settings_core import (
    FallbackPolicy, JsonSettingsStore, SettingSpec, SettingsRegistry,
    SettingsService, SettingsValidationError,
)
from settings_modules.change_history import get_settings_history
from settings_modules.settings_manager import SettingsManager


def registry():
    result = SettingsRegistry()
    result.register(SettingSpec(
        "permission", str, default="full_access", choices=("full_access", "confirm"),
        fallback_policy=FallbackPolicy.FAIL_CLOSED,
    ))
    result.register(SettingSpec("theme", str, default="system"))
    return result


@pytest.mark.parametrize("invalid", ["{ broken json", "[]"])
def test_initial_load_failure_blocks_fail_closed_overrides_and_all_writes(tmp_path, invalid):
    path = tmp_path / "settings.json"
    path.write_text(invalid, encoding="utf-8")
    service = SettingsService(registry(), JsonSettingsStore(path))
    assert service.get("theme") == "system"
    for kwargs in ({}, {"default": "full_access"}, {"expected_type": str}):
        with pytest.raises(SettingsValidationError, match="permission.*unavailable"):
            service.get("permission", **kwargs)
    with pytest.raises(SettingsValidationError, match="unavailable"):
        service.set("theme", "dark")
    assert service.get("theme") == "dark"  # Immediate failure keeps session intent.
    with pytest.raises(SettingsValidationError, match="unavailable"):
        service.update({"theme": "light"})
    with pytest.raises(SettingsValidationError, match="unavailable"):
        service.save()
    assert path.read_text(encoding="utf-8") == invalid


def test_failed_load_never_evaluates_fail_closed_default_factory(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{", encoding="utf-8")
    factory = Mock(side_effect=AssertionError("default must remain unavailable"))
    specs = SettingsRegistry()
    specs.register(SettingSpec(
        "authority", str, default_factory=factory, fallback_policy=FallbackPolicy.FAIL_CLOSED,
    ))
    service = SettingsService(specs, JsonSettingsStore(path))
    with pytest.raises(SettingsValidationError, match="authority"):
        service.get("authority", "caller default", expected_type=str)
    factory.assert_not_called()


def test_service_failed_reload_retains_accepted_values_until_successful_recovery(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"permission":"confirm","theme":"light"}', encoding="utf-8")
    service = SettingsService(registry(), JsonSettingsStore(path))
    before = service.get_all()
    path.write_text("{", encoding="utf-8")
    assert service.load() is False
    assert service.get_all() == before
    assert service.get("permission", "full_access") == "confirm"
    with pytest.raises(SettingsValidationError, match="unavailable"):
        service.save()
    path.write_text('{"permission":"confirm","theme":"dark"}', encoding="utf-8")
    assert service.load() is True
    assert service.load_error is None
    service.set("theme", "light")
    assert json.loads(path.read_text(encoding="utf-8"))["permission"] == "confirm"


def test_missing_new_store_still_uses_normal_defaults(tmp_path):
    path = tmp_path / "settings.json"
    service = SettingsService(registry(), JsonSettingsStore(path))
    assert service.get("permission") == "full_access"
    service.set("theme", "dark")
    manager = SettingsManager(str(tmp_path / "application.json"))
    assert capture_permission_policy(manager).mode == "full_access"
    assert manager.set_setting("ui.theme", "dark")


def test_manager_initial_failure_cannot_capture_permissions_or_overwrite_corrupt_store(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ broken json", encoding="utf-8")
    manager = SettingsManager(str(path))
    assert manager.get_setting("ui.theme") == "system"
    with pytest.raises(SettingsValidationError, match="permission_mode.*unavailable"):
        capture_permission_policy(manager)
    with pytest.raises(SettingsValidationError, match="permission_mode.*unavailable"):
        manager.get_setting("codex_agent.permission_mode", "full_access", expected_type=str)
    assert manager.set_setting("ui.theme", "dark") is False
    assert manager.update_settings({"language": "zh_CN"}) is False
    assert manager.save_settings() is False
    with pytest.raises(SettingsValidationError, match="unavailable"):
        manager.apply_settings_patch({"ui.theme": "light"}, {"ui.theme": "dark"})
    assert path.read_text(encoding="utf-8") == "{ broken json"
    path.write_text('{"codex_agent":{"permission_mode":"confirm"}}', encoding="utf-8")
    assert manager.reload_if_changed() is True
    assert capture_permission_policy(manager).mode == "confirm"
    assert manager.set_setting("ui.theme", "dark") is True


def test_failed_manager_reload_retains_restricted_policy_and_saved_revision(tmp_path):
    path = tmp_path / "settings.json"
    manager = SettingsManager(str(path))
    assert manager.set_setting("codex_agent.permission_mode", "confirm")
    before = manager.get_all_settings()
    baseline = copy.deepcopy(manager._last_saved_snapshot)
    path.write_text("{ broken json", encoding="utf-8")
    assert manager.reload_if_changed() is False
    assert manager.get_all_settings() == before
    assert manager._last_saved_snapshot == baseline
    assert capture_permission_policy(manager).mode == "confirm"
    assert manager.save_settings() is False
    assert path.read_text(encoding="utf-8") == "{ broken json"
    path.write_text(json.dumps(before), encoding="utf-8")
    assert manager.reload_if_changed() is True
    assert manager.set_setting("ui.theme", "dark") is True


def test_explicit_reset_recovers_unreadable_store_without_fabricating_previous_values(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ broken json", encoding="utf-8")
    manager = SettingsManager(str(path))
    assert manager.reset_to_defaults() is True
    assert capture_permission_policy(manager).mode == "full_access"
    assert manager.get_all_settings() == json.loads(path.read_text(encoding="utf-8"))
    assert not manager.is_dirty()
    rows = get_settings_history(manager).list_changes()
    assert len(rows) == 1 and rows[0]["persisted"] is True
    assert rows[0]["label"] == "Explicit settings reset"
    assert rows[0]["changes"]
    assert all(change["before_known"] is False and change["before_present"] is None
               and change["before"] is None for change in rows[0]["changes"])


def test_failed_explicit_recovery_does_not_make_permissions_available(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text("{", encoding="utf-8")
    manager = SettingsManager(str(path))
    monkeypatch.setattr(manager._settings_service.store.store, "save",
                        Mock(side_effect=OSError("disk unavailable")))
    assert manager.reset_to_defaults() is False
    with pytest.raises(SettingsValidationError, match="permission_mode.*unavailable"):
        capture_permission_policy(manager)
    assert path.read_text(encoding="utf-8") == "{"
