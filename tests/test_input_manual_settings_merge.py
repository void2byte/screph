"""Manual input drafts merge through their owner without losing fresh fields."""
from types import SimpleNamespace

import pytest

from screph_input import settings
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.agent_settings import InputSettingsService, PREFIX
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import input_emulation_tab as ui


@pytest.fixture
def draft(qtbot, monkeypatch, tmp_path):
    import gui.base_tab
    monkeypatch.setattr(gui.base_tab, "get_translation_manager", lambda: SimpleNamespace(
        language_changed=SimpleNamespace(connect=lambda slot: None)))
    path = tmp_path / "input.json"
    monkeypatch.setattr(settings, "settings_file_path", lambda: path)
    monkeypatch.setattr(ui, "input_emulator", SimpleNamespace(
        list_monitors=lambda: [], set_connection_mode=lambda value: None,
        set_active_monitor=lambda value: None, set_mouse_speed_factor=lambda value: None,
        set_typing_speed_factor=lambda value: None))
    monkeypatch.setattr(ui, "QSerialPortInfo", SimpleNamespace(availablePorts=lambda: []))
    monkeypatch.setattr(ui.notifications, "critical", lambda *args: None)
    tab = ui.InputEmulationSettingsTab()
    qtbot.addWidget(tab)
    tab.load_config({})
    return tab, path


@pytest.mark.parametrize("fresh_speed", [1.5, 1.25])
def test_manual_save_preserves_external_field_across_two_actual_saves(draft, fresh_speed):
    tab, path = draft
    service = InputSettingsService()
    key = PREFIX + "typing_speed"
    service.apply({key: fresh_speed}, {key: service.read(key)["revision"]})
    tab.mouse_slider.setValue(13)
    first = tab.get_config()["INPUT_EMULATION"]
    assert first["typing_speed"] == fresh_speed
    assert first["mouse_move_duration"] == 1.3
    assert tab._loaded_input_settings == first
    assert tab.typing_slider.value() == round(fresh_speed * 10)
    second = tab.get_config()["INPUT_EMULATION"]
    assert second == first == settings.load_input_emulation_settings(allow_missing=False)


def test_manual_same_field_conflict_keeps_disk_and_user_draft(draft):
    tab, path = draft
    tab.mouse_slider.setValue(13)
    settings.update_input_emulation_settings(lambda current: {**current, "mouse_move_duration": 1.7})
    before = path.read_bytes()
    with pytest.raises(settings.InputEmulationSettingsError, match="draft_conflict"):
        tab.get_config()
    assert path.read_bytes() == before
    assert tab.mouse_slider.value() == 13
    assert tab._loaded_input_settings["mouse_move_duration"] == settings.DEFAULT_MOUSE_MOVE_DURATION


def test_profile_implied_fields_are_one_atomic_draft_group(draft):
    tab, path = draft
    settings.update_input_emulation_settings(lambda current: {**current, "hid_interface_number": 9})
    before = path.read_bytes()
    tab.usb_profile_combo.setCurrentIndex(tab.usb_profile_combo.findData("hid_only"))
    with pytest.raises(settings.InputEmulationSettingsError, match="draft_conflict"):
        tab.get_config()
    assert path.read_bytes() == before


def test_first_save_uses_actual_owner_defaults_and_profile_save_is_complete(draft):
    tab, path = draft
    assert not path.exists()
    assert tab.get_config()["INPUT_EMULATION"] == settings.default_input_emulation_settings()
    tab.usb_profile_combo.setCurrentIndex(tab.usb_profile_combo.findData("hid_only"))
    saved = tab.get_config()["INPUT_EMULATION"]
    for key, value in settings.arduino_usb_profile_settings("hid_only").items():
        assert saved[key] == value
    assert tab.get_config()["INPUT_EMULATION"] == saved
