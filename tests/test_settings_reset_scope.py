"""Scope regressions for preferences that must participate in user reset."""

import pytest

from settings_core import SettingsValidationError
from settings_modules.agent_settings import AgentSettingsService
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_registry import build_settings_registry
from voice_control.runtime_settings import VoiceRecognizerRuntimeState
from voice_control.settings_defaults import get_voice_control_default_settings


def test_voice_commit_mode_is_a_registered_user_preference():
    registry = build_settings_registry()
    spec = registry.get("main.recognition_mode")
    assert spec is not None
    assert spec.owner == "voice_control"
    assert str(spec.scope) == "user"
    assert spec.default_value() == get_voice_control_default_settings()["main"]["recognition_mode"]
    assert spec.value_type is int
    assert spec.validate(2) == 2
    with pytest.raises(SettingsValidationError):
        spec.validate(3)
    with pytest.raises(SettingsValidationError):
        spec.validate(True)


def test_voice_commit_mode_reset_reaches_persistence_and_runtime(tmp_path):
    key = "main.recognition_mode"
    path = tmp_path / "settings.json"
    manager = SettingsManager(str(path))
    assert manager.set_setting(key, 2) is True
    assert VoiceRecognizerRuntimeState.load(manager).recognition_commit_mode == 2

    owner = AgentSettingsService(manager, manager._settings_registry)
    before = owner.read(key)
    receipt = owner.apply(
        {key: owner.registry.get(key).default_value()},
        {key: before["revision"]},
    )

    assert receipt["persisted"] is True
    assert receipt["before"] == {key: 2}
    expected = get_voice_control_default_settings()["main"]["recognition_mode"]
    assert VoiceRecognizerRuntimeState.load(manager).recognition_commit_mode == expected
    reloaded = SettingsManager(str(path))
    assert VoiceRecognizerRuntimeState.load(reloaded).recognition_commit_mode == expected


def test_input_profile_fields_are_only_available_to_explicit_user_owner():
    from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.agent_settings import InputSettingsService

    ordinary = InputSettingsService()
    user_owner = InputSettingsService(include_profile_fields=True)
    key = "INPUT_EMULATION.hid_vendor_id"
    assert ordinary.registry.get(key) is None
    assert user_owner.registry.get(key) is not None


def test_input_custom_hid_identifiers_survive_reset_checkpoint_restore(monkeypatch, tmp_path):
    from screph_input import settings as input_owner
    from screen_selector.cv.timeline import settings as timeline_owner
    from settings_modules.application_history import ApplicationSettingsHistory
    from settings_modules.application_reset import ApplicationSettingsReset
    from settings_modules.change_history import get_settings_history

    monkeypatch.setattr(input_owner, "settings_file_path", lambda: tmp_path / "input.json")
    monkeypatch.setattr(timeline_owner, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    manager = SettingsManager(str(tmp_path / "central.json"))
    history = get_settings_history(manager)
    original = input_owner.default_input_emulation_settings()
    original.update(input_owner.arduino_usb_profile_settings("hid_only"))
    original["hid_vendor_id"] = 0x1234
    original["hid_product_id"] = 0x5678
    input_owner.save_input_emulation_settings(original, history=history)

    reset = ApplicationSettingsReset(manager)
    preview = reset.prepare_reset()
    result = reset.apply_reset(preview)
    assert result["status"] == "applied"
    factory = input_owner.default_input_emulation_settings()
    reset_values = input_owner.load_input_emulation_settings(allow_missing=False)
    assert reset_values["hid_vendor_id"] == factory["hid_vendor_id"]
    assert reset_values["hid_product_id"] == factory["hid_product_id"]

    restoration = ApplicationSettingsHistory(manager)
    restore_preview = restoration.prepare_restore(result["checkpoint"]["id"])
    restored = restoration.restore(restore_preview)
    assert restored["status"] == "applied"
    assert input_owner.load_input_emulation_settings(allow_missing=False) == original
