"""Platform choices and tty identity in the input settings widget."""

from ui_common.combobox import combo_item_enabled
from types import SimpleNamespace

import pytest

from screph_input import settings
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import input_emulation_tab as ui


@pytest.fixture
def input_tab(qtbot, monkeypatch):
    import gui.base_tab
    monkeypatch.setattr(gui.base_tab, "get_translation_manager", lambda: SimpleNamespace(
        language_changed=SimpleNamespace(connect=lambda _slot: None),
    ))
    monitors = [dict(id="HDMI-1", rect=(0, 0, 1920, 1080), width=1920, height=1080, is_primary=True)]
    monkeypatch.setattr(ui, "input_emulator", SimpleNamespace(
        list_monitors=lambda: monitors, set_connection_mode=lambda _mode: None,
        set_active_monitor=lambda _monitor: None,
        prepare_connection_mode=lambda _mode: pytest.fail("choosing uinput must not open or install anything"),
    ))
    monkeypatch.setattr(ui, "QSerialPortInfo", SimpleNamespace(availablePorts=lambda: []))
    monkeypatch.setattr(ui, "sys", SimpleNamespace(platform="linux"))
    tab = ui.InputEmulationSettingsTab()
    qtbot.addWidget(tab)
    return tab


def test_linux_uinput_choice_disables_arduino_controls_without_installation(input_tab):
    combo = input_tab.connection_mode_combo
    assert combo_item_enabled(combo, combo.findData("uinput"))
    assert not combo_item_enabled(combo, combo.findData("faker_input"))
    combo.setCurrentIndex(combo.findData("uinput"))
    assert combo.currentData() == "uinput"
    assert not input_tab.port_combo.isEnabled()
    assert not input_tab.usb_profile_combo.isEnabled()
    assert not input_tab.flash_group.isEnabled()
    input_tab.retranslate_ui()
    assert combo.currentData() == "uinput"


def test_saved_unsupported_backend_remains_selected_and_does_not_fallback(input_tab, monkeypatch):
    config = {**settings.default_input_emulation_settings(), "connection_mode": "faker_input"}
    monkeypatch.setattr(input_tab, "_load_local_settings", lambda: config)
    input_tab.load_config({})
    combo = input_tab.connection_mode_combo
    assert combo.currentData() == "faker_input"
    assert not combo_item_enabled(combo, combo.currentIndex())
    assert not input_tab.flash_group.isEnabled()


def test_windows_menu_keeps_incompatible_uinput_selection_visible(input_tab, monkeypatch):
    combo = input_tab.connection_mode_combo
    combo.setCurrentIndex(combo.findData("uinput"))
    monkeypatch.setattr(ui, "sys", SimpleNamespace(platform="win32"))
    input_tab._apply_platform_backend_choices()
    assert combo.currentData() == "uinput"
    assert not combo_item_enabled(combo, combo.currentIndex())
    assert combo_item_enabled(combo, combo.findData("faker_input"))


def test_linux_ports_use_system_location_and_preserve_missing_exact_selection(input_tab, monkeypatch):
    info = SimpleNamespace(portName=lambda: "ttyACM0", systemLocation=lambda: "/dev/ttyACM0", description=lambda: "Arduino")
    monkeypatch.setattr(ui, "QSerialPortInfo", SimpleNamespace(availablePorts=lambda: [info]))
    input_tab._populate_ports("/dev/ttyACM0")
    assert input_tab.port_combo.currentData() == "/dev/ttyACM0"
    assert input_tab._get_current_port() == "/dev/ttyACM0"
    input_tab._populate_ports("/dev/ttyacm0")
    assert input_tab.port_combo.currentData() == "/dev/ttyacm0"
    assert input_tab._get_current_port() == "/dev/ttyacm0"
    assert input_tab.port_combo.findData("/dev/ttyACM0") >= 0
    input_tab.port_combo.setEditText("/dev/serial/by-id/SelectedArduino")
    assert input_tab._get_current_port() == "/dev/serial/by-id/SelectedArduino"
    input_tab._on_refresh_ports()
    assert input_tab._get_current_port() == "/dev/serial/by-id/SelectedArduino"


def test_linux_port_snapshots_and_bootloader_identity_are_case_sensitive(input_tab, monkeypatch):
    def info(path):
        return SimpleNamespace(portName=lambda: path.rsplit("/", 1)[1], systemLocation=lambda: path,
                               description=lambda: "Arduino", manufacturer=lambda: "", serialNumber=lambda: "id")

    ports = [info("/dev/ttyACM0")]
    monkeypatch.setattr(input_tab, "_available_port_infos", lambda: list(ports))
    before = input_tab._port_snapshot()
    assert list(before) == ["/dev/ttyACM0"]
    input_tab._flash_request = {"before_snapshot": before, "sketch_port": "/dev/ttyACM0"}
    ports[:] = [info("/dev/ttyacm0")]
    assert input_tab._find_bootloader_port() == "/dev/ttyacm0"
