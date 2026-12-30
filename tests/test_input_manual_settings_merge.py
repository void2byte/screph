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
        set_active_monitor=lambda value: None, set_mouse_speed_factor=lambda _: pytest.fail("draft changed live speed"),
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
    tab.mouse_speed.setText("1.3")
    first = tab.get_config()["INPUT_EMULATION"]
    assert first["typing_speed"] == fresh_speed
    assert first["mouse_move_duration"] == 1 / 1.3
    assert tab._loaded_input_settings == first
    assert tab.typing_slider.value() == round(fresh_speed * 10)
    second = tab.get_config()["INPUT_EMULATION"]
    assert second == first == settings.load_input_emulation_settings(allow_missing=False)


def test_manual_same_field_conflict_keeps_disk_and_user_draft(draft):
    tab, path = draft
    tab.mouse_speed.setText("1.3")
    settings.update_input_emulation_settings(lambda current: {**current, "mouse_move_duration": 1.7})
    before = path.read_bytes()
    with pytest.raises(settings.InputEmulationSettingsError, match="draft_conflict"):
        tab.get_config()
    assert path.read_bytes() == before
    assert tab.mouse_speed.text() == "1.3"
    assert tab._loaded_input_settings["mouse_move_duration"] == settings.DEFAULT_MOUSE_MOVE_DURATION


@pytest.mark.parametrize("speed", [10.4, 1.4, 1.2345678901234567])
def test_mouse_speed_shows_reciprocal_and_preserves_exact_duration(draft, speed):
    tab, path = draft
    duration = 1 / speed
    settings.update_input_emulation_settings(lambda current: {**current, "mouse_move_duration": duration})
    original = path.read_bytes()
    tab.load_config({})
    assert path.read_bytes() == original
    assert float(tab.mouse_speed.text()) == pytest.approx(speed)
    tab.typing_slider.setValue(15)
    for _ in range(2):
        saved = tab.get_config()["INPUT_EMULATION"]
        assert saved["typing_speed"] == 1.5
        assert saved["mouse_move_duration"] == duration
        assert settings.load_input_emulation_settings(allow_missing=False) == saved


def test_mouse_speed_rejects_invalid_draft(draft):
    tab, path = draft
    tab.mouse_speed.setText("10,4")
    assert tab.get_config()["INPUT_EMULATION"]["mouse_move_duration"] == 1 / 10.4
    original = path.read_bytes()
    tab.load_config({"INPUT_EMULATION": {"mouse_move_duration": 0}})
    assert tab.mouse_speed.text() == ""
    for value in ("", "0", "-2", "inf", "nan", "wrong"):
        tab.mouse_speed.setText(value)
        with pytest.raises(settings.InputEmulationSettingsError):
            tab.get_config()
        assert path.read_bytes() == original


def test_mouse_speed_refreshes_concurrent_change(draft):
    tab, _ = draft
    tab.mouse_speed.setText("10.4")
    tab.get_config()
    settings.update_input_emulation_settings(lambda current: {**current, "mouse_move_duration": 1 / 1.4})
    assert tab.get_config()["INPUT_EMULATION"]["mouse_move_duration"] == 1 / 1.4
    assert tab.mouse_speed.text() == "1.4"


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
