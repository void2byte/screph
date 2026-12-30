from __future__ import annotations

import json

import pytest

from llm.core.profiles import LLMProfileService
from settings_modules.settings_manager import SettingsManager, SettingsPatchConflictError


@pytest.fixture
def selection_service(tmp_path):
    manager = SettingsManager(str(tmp_path / "settings.json"))
    assert manager.set_setting("llm.profiles", {
        "shared": {"label": "Shared", "kind": "direct", "model": "provider/base"},
    })
    return LLMProfileService(manager)


def _disk(manager):
    with open(manager.settings_path, encoding="utf-8") as stream:
        return json.load(stream)


def test_batch_persists_all_roles_and_keeps_individual_overrides(selection_service):
    service = selection_service
    manager = service.settings_manager
    service.set_role_selection("test", "shared", "provider/test")
    service.set_roles_selection(("agent", "cv", "codegen"), "shared", "provider/common")

    reloaded = LLMProfileService(SettingsManager(manager.settings_path))
    for role in ("agent", "cv", "codegen"):
        assert reloaded.get_role_profile_id(role) == "shared"
        assert reloaded.get_role_model_id(role) == "provider/common"
    assert reloaded.get_role_model_id("test") == "provider/test"

    service.set_role_selection("cv", "shared", "provider/vision")
    assert service.get_role_model_id("cv") == "provider/vision"
    assert service.get_role_model_id("agent") == "provider/common"


def test_batch_validates_every_role_before_any_write(selection_service):
    manager = selection_service.settings_manager
    before = manager.get_all_settings()
    with pytest.raises(ValueError, match="Unknown LLM role"):
        selection_service.set_roles_selection(("agent", "unknown"), "shared", "new")
    assert manager.get_all_settings() == before == _disk(manager)


def test_batch_failed_save_does_not_activate_any_role(selection_service, monkeypatch):
    manager = selection_service.settings_manager
    before = manager.get_all_settings()

    def fail_save(_payload):
        raise OSError("simulated unavailable settings storage")

    monkeypatch.setattr(manager._settings_service.store.store, "save", fail_save)
    with pytest.raises(RuntimeError, match="Failed to save LLM role selections"):
        selection_service.set_roles_selection(("agent", "cv"), "shared", "new")
    assert manager.get_all_settings() == before == _disk(manager)


def test_batch_conflicting_edit_preserves_all_other_roles(selection_service, monkeypatch):
    manager = selection_service.settings_manager
    original_apply = manager.apply_settings_patch
    before_agent = selection_service.get_role_selection("agent")

    def concurrent_apply(patch, expected_values):
        other = SettingsManager(manager.settings_path)
        assert other.set_setting("llm.roles.cv.model_id", "provider/concurrent")
        return original_apply(patch, expected_values)

    monkeypatch.setattr(manager, "apply_settings_patch", concurrent_apply)
    with pytest.raises(SettingsPatchConflictError):
        selection_service.set_roles_selection(("agent", "cv"), "shared", "new")
    reloaded = LLMProfileService(SettingsManager(manager.settings_path))
    assert reloaded.get_role_selection("agent") == before_agent
    assert reloaded.get_role_model_id("cv") == "provider/concurrent"


def test_single_assignment_and_profile_deletion_survive_failed_write(selection_service, monkeypatch):
    service = selection_service
    manager = service.settings_manager
    service.set_role_selection("agent", "shared", "previous")
    before = manager.get_all_settings()
    deleted = []
    monkeypatch.setattr(service, "_delete_secret", deleted.append)

    def fail_save(_payload):
        raise OSError("simulated unavailable settings storage")

    monkeypatch.setattr(manager._settings_service.store.store, "save", fail_save)
    with pytest.raises(RuntimeError):
        service.set_role_selection("agent", "", "")
    with pytest.raises(RuntimeError):
        service.delete_profile("shared")
    assert manager.get_all_settings() == before == _disk(manager)
    assert deleted == []


def test_profile_deletion_resets_only_its_roles_after_reload(selection_service, monkeypatch):
    service = selection_service
    manager = service.settings_manager
    service.set_roles_selection(("agent", "model_training"), "shared", "pinned")
    deleted = []
    monkeypatch.setattr(service, "_delete_secret", deleted.append)
    service.delete_profile("shared")
    reloaded = LLMProfileService(SettingsManager(manager.settings_path))
    assert not reloaded.list_profiles()
    for role in ("agent", "model_training"):
        assert reloaded.get_role_model_choice(role) == ("", "")
    assert deleted == ["LLM_PROFILE_SHARED_API_KEY"]
