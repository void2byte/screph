from __future__ import annotations

from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket

from ui_common import notifications

import json
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from screph_input import settings
from screph_input.input_devices import (
    arduino_protocol, actions, relative_input, motion, protocol,
)
from screph_input.input_devices.arduino_protocol import (
    ArduinoInputEmulator,
    InputEmulationError,
)
from screen_selector.selector.application.save_profile_service import (
    build_save_profile_preview,
    get_default_save_profile,
)
from screen_selector.selector.persistence.save_strategies import (
    InputEmulationSaveStrategy,
    SaveContext,
)


class _OpenSerial:
    is_open = True


class _SerialPort:
    instances: list["_SerialPort"] = []

    def __init__(self, port):
        self.opened = False
        self.closed = False
        self.port_name = port
        self.__class__.instances.append(self)

    def open(self) -> None:
        self.opened = True

    @property
    def is_open(self) -> bool:
        return self.opened and not self.closed

    def close(self) -> None:
        self.closed = True

    def errorString(self) -> str:
        return ""


def _patch_serial_initialization(monkeypatch: pytest.MonkeyPatch) -> None:
    _SerialPort.instances.clear()
    monkeypatch.setattr(
        relative_input,
        "load_settings",
        lambda: {"port": "COM12", "baud_rate": 115200},
    )
    monkeypatch.setattr(arduino_protocol, "available_ports", lambda: [{"port": "COM12"}])
    monkeypatch.setattr(arduino_protocol, "serial_connection", _SerialPort)
    monkeypatch.setattr(relative_input.time, "sleep", lambda _delay: None)


def test_settings_save_creates_runtime_directory_atomically(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    target = tmp_path / "nested" / "input_emulation_settings.json"
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    settings.save_input_emulation_settings({"port": "COM12"})

    assert json.loads(target.read_text(encoding="utf-8")) == {
        "INPUT_EMULATION": {"port": "COM12"}
    }
    assert not target.with_suffix(".json.tmp").exists()


def test_settings_missing_file_uses_defaults_only_when_allowed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    target = tmp_path / "missing.json"
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    assert settings.load_input_emulation_settings(allow_missing=True)["port"] == ""
    with pytest.raises(settings.InputEmulationSettingsError, match="connection mode"):
        settings.load_input_emulation_settings(allow_missing=False)


def test_settings_malformed_json_is_explicit_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    target = tmp_path / "settings.json"
    target.write_text("{", encoding="utf-8")
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    with pytest.raises(settings.InputEmulationSettingsError, match="Cannot read"):
        settings.load_input_emulation_settings(allow_missing=True)


def test_settings_reject_legacy_numeric_monitor_index(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    target = tmp_path / "settings.json"
    target.write_text(
        json.dumps({"INPUT_EMULATION": {"active_monitor": 1}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    with pytest.raises(
        settings.InputEmulationSettingsError,
        match="stable Qt screen name",
    ):
        settings.load_input_emulation_settings(allow_missing=True)


def test_reset_input_emulation_settings_quarantines_invalid_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    target = tmp_path / "input_emulation_settings.json"
    legacy_payload = {"INPUT_EMULATION": {"active_monitor": -1, "port": "COM7"}}
    target.write_text(json.dumps(legacy_payload), encoding="utf-8")
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    defaults, archived_path = settings.reset_input_emulation_settings_to_defaults(
        "legacy numeric monitor index"
    )

    assert defaults["active_monitor"] == settings.ALL_MONITORS_ID
    assert archived_path is not None
    assert archived_path.exists()
    assert json.loads(archived_path.read_text(encoding="utf-8")) == legacy_payload
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["INPUT_EMULATION"]["active_monitor"] == settings.ALL_MONITORS_ID
    assert saved["INPUT_EMULATION"]["port"] == ""


def test_input_emulation_tab_invalid_monitor_does_not_expand_target(
    monkeypatch: pytest.MonkeyPatch,
):
    from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import (
        input_emulation_tab,
    )

    class _Combo:
        def __init__(self) -> None:
            self.index = -1

        def findData(self, value: object) -> int:
            return 0 if value == settings.ALL_MONITORS_ID else -1

        def setCurrentIndex(self, index: int) -> None:
            self.index = index

    class _LineEdit:
        def setText(self, _value: str) -> None:
            pass

    class _SpinBox:
        def setValue(self, _value: int) -> None:
            pass

    class _Slider:
        def setValue(self, _value: int) -> None:
            pass

    class _Tab:
        def tr(self, text: str) -> str:
            return text

    tab = _Tab()
    tab.monitor_combo = _Combo()
    tab.baud_edit = _SpinBox()
    tab.typing_slider = _Slider()
    tab.typing_preferences = SimpleNamespace(set_values=lambda _values: None)
    tab.avrdude_path_edit = _LineEdit()
    tab.hex_path_edit = _LineEdit()
    tab._last_valid_monitor_id = settings.ALL_MONITORS_ID
    tab._load_local_settings = lambda: {}
    tab._populate_ports = lambda *_args, **_kwargs: None

    applied_monitors: list[str] = []
    warning_calls: list[tuple] = []
    monkeypatch.setattr(
        input_emulation_tab.input_emulator,
        "set_active_monitor",
        applied_monitors.append,
    )
    monkeypatch.setattr(
        notifications,
        "critical",
        lambda *args, **_kwargs: warning_calls.append(args),
    )

    input_emulation_tab.InputEmulationSettingsTab.load_config(
        tab,
        {"INPUT_EMULATION": {"active_monitor": -1}},
    )

    assert tab.monitor_combo.index == -1
    assert tab._last_valid_monitor_id == settings.ALL_MONITORS_ID
    assert applied_monitors == []
    assert warning_calls


def test_input_emulation_tab_profile_selection_updates_firmware_and_transport() -> None:
    from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import (
        input_emulation_tab,
    )

    class _Combo:
        def __init__(self, value: str) -> None:
            self.value = value
            self.enabled = True

        def currentData(self) -> str:
            return self.value

        def setEnabled(self, enabled: bool) -> None:
            self.enabled = enabled

    class _LineEdit:
        def __init__(self) -> None:
            self.value = ""

        def setText(self, value: str) -> None:
            self.value = value

    class _Tab:
        pass

    tab = _Tab()
    tab.connection_mode_combo = _Combo(settings.ARDUINO_CONNECTION_MODE_HID)
    tab.usb_profile_combo = _Combo(settings.ARDUINO_USB_PROFILE_INPUT_ONLY)
    tab.hex_path_edit = _LineEdit()
    tab._loaded_input_settings = {}
    tab._get_connection_mode = lambda: (
        input_emulation_tab.InputEmulationSettingsTab._get_connection_mode(tab)
    )
    tab._get_usb_profile = lambda: (
        input_emulation_tab.InputEmulationSettingsTab._get_usb_profile(tab)
    )
    tab._update_connection_mode_ui = lambda: (
        input_emulation_tab.InputEmulationSettingsTab._update_connection_mode_ui(tab)
    )

    input_emulation_tab.InputEmulationSettingsTab._on_usb_profile_changed(tab, 0)

    assert Path(tab.hex_path_edit.value).name == "leonardo_input_only.ino.hex"
    assert tab._loaded_input_settings == {}  # An unsaved profile preserves the CAS baseline.


def test_explicitly_selected_generic_usb_serial_port_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_serial_initialization(monkeypatch)
    monkeypatch.setattr(relative_input, "_load_tracks", lambda _path: [])
    emulator = ArduinoInputEmulator()
    monkeypatch.setattr(
        emulator,
        "refresh_windows_mouse_tuning",
        lambda **_kwargs: None,
    )

    assert emulator.initialize() is True
    assert _SerialPort.instances[0].port_name == "COM12"
    emulator.cleanup()


def test_initialize_closes_serial_when_runtime_asset_loading_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_serial_initialization(monkeypatch)
    monkeypatch.setattr(
        relative_input,
        "_load_tracks",
        lambda _path: (_ for _ in ()).throw(InputEmulationError("missing tracks")),
    )
    emulator = ArduinoInputEmulator()

    with pytest.raises(InputEmulationError, match="missing tracks"):
        emulator.initialize()

    assert _SerialPort.instances[0].closed is True
    assert emulator.serial is None


@pytest.mark.parametrize("value", ["Привет", "hello\u0000", 256, -1])
def test_arduino_key_codes_reject_values_that_firmware_would_corrupt(value):
    emulator = ArduinoInputEmulator()

    if isinstance(value, str) and len(value) > 1:
        with pytest.raises(InputEmulationError, match="printable ASCII"):
            emulator.validate_text(value)
    else:
        with pytest.raises(InputEmulationError):
            emulator._key_code(value)


def test_key_press_releases_key_when_delay_fails(monkeypatch: pytest.MonkeyPatch):
    emulator = ArduinoInputEmulator()
    events: list[tuple[int, int]] = []
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(
        emulator,
        "_send_command",
        lambda flag, **kwargs: events.append((flag, kwargs["key"])),
    )
    monkeypatch.setattr(
        actions.input_safety_coordinator(),
        "wait",
        lambda _delay, **_kwargs: (_ for _ in ()).throw(RuntimeError("interrupted")),
    )

    with pytest.raises(RuntimeError, match="interrupted"):
        emulator.key_press_with_delay("a")

    assert events == [
        (protocol.FLAG_KEYPRESS, ord("a")),
        (protocol.FLAG_KEYRELEASE, ord("a")),
    ]
    assert emulator._pressed_keys == set()


def test_shortcut_releases_modifiers_when_main_key_fails(
    monkeypatch: pytest.MonkeyPatch,
):
    emulator = ArduinoInputEmulator()
    events: list[tuple[int, int]] = []
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(relative_input.time, "sleep", lambda _delay: None)

    def send(flag: int, **kwargs) -> None:
        key = kwargs["key"]
        events.append((flag, key))
        if flag == protocol.FLAG_KEYPRESS and key == ord("a"):
            raise RuntimeError("write failed")

    monkeypatch.setattr(emulator, "_send_command", send)

    with pytest.raises(RuntimeError, match="write failed"):
        emulator.send_shortcut("ctrl", "a")

    assert events[-1] == (protocol.FLAG_KEYRELEASE, 128)
    assert emulator._pressed_keys == set()


def test_numeric_hotkey_api_keeps_hid_codes(monkeypatch: pytest.MonkeyPatch):
    emulator = ArduinoInputEmulator()
    events: list[tuple[int, int]] = []
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(relative_input.time, "sleep", lambda _delay: None)
    monkeypatch.setattr(
        emulator,
        "_send_command",
        lambda flag, **kwargs: events.append((flag, kwargs["key"])),
    )

    assert emulator.hotkey(128, ord("a")) is True
    assert events == [
        (protocol.FLAG_KEYPRESS, 128),
        (protocol.FLAG_KEYPRESS, ord("a")),
        (protocol.FLAG_KEYRELEASE, ord("a")),
        (protocol.FLAG_KEYRELEASE, 128),
    ]


@pytest.mark.parametrize("api", ["send_shortcut", "hotkey", "multi_hotkey"])
@pytest.mark.parametrize("key,modifiers,expected_key,expected_modifiers", [
    ("P", ["ALT"], ord("p"), [130]),
    ("C", ["CTRL"], ord("c"), [128]),
    ("P", ["CTRL", "SHIFT"], ord("p"), [128, 129]),
    (ord("P"), [128], ord("P"), [128]),
    ("F1", ["ALT"], 194, [130]),
])
def test_shortcut_letters_use_only_explicit_modifiers(
    monkeypatch, api, key, modifiers, expected_key, expected_modifiers,
):
    if api == "hotkey" and len(modifiers) != 1:
        pytest.skip("Two-key API admits one modifier")
    emulator = ArduinoInputEmulator()
    events = []
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(emulator, "_wait", lambda _: None)
    monkeypatch.setattr(emulator, "_send_command",
                        lambda flag, **kwargs: events.append((flag, kwargs["key"])))
    if api == "send_shortcut":
        result = emulator.send_shortcut(modifiers, key)
    elif api == "hotkey":
        result = emulator.hotkey(modifiers[0], key)
    else:
        result = emulator.multi_hotkey(key, modifiers)
    assert result is True
    assert events == [*((protocol.FLAG_KEYPRESS, mod) for mod in expected_modifiers),
                      (protocol.FLAG_KEYPRESS, expected_key),
                      (protocol.FLAG_KEYRELEASE, expected_key),
                      *((protocol.FLAG_KEYRELEASE, mod) for mod in reversed(expected_modifiers))]
    assert emulator._pressed_keys == set()


def test_stop_input_releases_all_tracked_hid_state(
    monkeypatch: pytest.MonkeyPatch,
):
    emulator = ArduinoInputEmulator()
    emulator.serial = _OpenSerial()
    emulator._pressed_keys.update({ord("a"), 128})
    emulator._pressed_mouse_buttons.add(protocol.MOUSE_LEFT)
    events: list[tuple[int, int]] = []
    monkeypatch.setattr(
        emulator,
        "_send_command",
        lambda flag, **kwargs: events.append((flag, kwargs["key"])),
    )

    assert emulator.stop_input() is True

    assert set(events) == {
        (protocol.FLAG_KEYRELEASE, ord("a")),
        (protocol.FLAG_KEYRELEASE, 128),
        (protocol.FLAG_MOUSERELEASE, protocol.MOUSE_LEFT),
    }
    assert emulator._pressed_keys == set()
    assert emulator._pressed_mouse_buttons == set()


def test_drag_releases_mouse_button_when_movement_fails(monkeypatch):
    points = iter([(10, 10), (100, 100)])
    monkeypatch.setattr(actions, "_get_random_point_in_area", lambda _area: next(points))
    device = ArduinoInputEmulator()
    events = []
    def replay(_path):
        raise RuntimeError("movement failed")

    monkeypatch.setattr(device, "initialize", lambda: True)
    monkeypatch.setattr(device, "validate_target", lambda *_point: None)
    monkeypatch.setattr(device, "move_to", lambda *_point: None)
    from screph_input.input_devices.motion import RecordedDragPath, ScreenMotionPlan
    monitor = (0, 0, 200, 200)
    monkeypatch.setattr(device, "list_monitors", lambda: [{"id": "test", "rect": monitor}])
    monkeypatch.setattr(device, "prepare_drag_path",
                        lambda x, y, _duration: RecordedDragPath((10, 10), (x, y), ScreenMotionPlan((), (), (monitor,))))
    monkeypatch.setattr(device, "replay_drag_path", replay)
    monkeypatch.setattr(device, "get_cursor_position", lambda: (10, 10))
    monkeypatch.setattr(device, "mouse_down", lambda button: events.append(("down", button)))
    monkeypatch.setattr(device, "mouse_up", lambda button: events.append(("up", button)))

    class Wrapper:
        @contextmanager
        def action(self, cancel_event):
            yield device, {}

        def cleanup(self):
            pass

    owner = actions.InputActions(emulator=Wrapper())
    monkeypatch.setattr(owner, "_wait", lambda _delay: None)
    with pytest.raises(RuntimeError, match="movement failed"):
        owner.drag_from_to((0, 0, 10, 10), (50, 50, 10, 10))
    assert events == [("down", "left"), ("up", "left")]


def test_move_to_uses_global_coordinates_without_monitor_offset(
    monkeypatch: pytest.MonkeyPatch,
):
    emulator = ArduinoInputEmulator()
    monkeypatch.setattr(emulator, "_prepare_windows_movement", lambda: None)
    emulator._active_monitor_id = r"\\.\DISPLAY2"
    positions = iter([(110, 20), (110, 20), (150, 40)])
    sent: list[list[tuple[int, int, int]]] = []
    monitors = [
        {
            "id": r"\\.\DISPLAY2",
            "rect": (100, 0, 300, 200),
        }
    ]
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(emulator, "list_monitors", lambda: monitors)
    monkeypatch.setattr(emulator, "get_cursor_position", lambda: next(positions))
    monkeypatch.setattr(
        emulator,
        "_commands_for_delta",
        lambda delta, _start: [(delta[0], delta[1], 0)],
    )
    monkeypatch.setattr(emulator, "_send_movement_commands", lambda commands, start: sent.append((commands, start)))
    monkeypatch.setattr(emulator, "_wait_for_cursor", lambda *_args, **_kwargs: True)

    assert emulator.move_to(150, 40) is True
    assert sent == [([(40, 20, 0)], (110, 20))]


def test_move_to_rejects_target_outside_selected_monitor(
    monkeypatch: pytest.MonkeyPatch,
):
    emulator = ArduinoInputEmulator()
    emulator._active_monitor_id = r"\\.\DISPLAY2"
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(
        emulator,
        "list_monitors",
        lambda: [
            {
                "id": r"\\.\DISPLAY2",
                "rect": (100, 0, 300, 200),
            }
        ],
    )

    with pytest.raises(InputEmulationError, match="outside the selected monitor"):
        emulator.move_to(50, 40)


def test_move_to_rejects_virtual_desktop_gap(
    monkeypatch: pytest.MonkeyPatch,
):
    emulator = ArduinoInputEmulator()
    monkeypatch.setattr(emulator, "initialize", lambda: True)
    monkeypatch.setattr(
        emulator,
        "list_monitors",
        lambda: [
            {"id": r"\\.\DISPLAY1", "rect": (0, 0, 100, 100)},
            {"id": r"\\.\DISPLAY2", "rect": (200, 0, 300, 100)},
        ],
    )

    with pytest.raises(InputEmulationError, match="virtual-desktop gap"):
        emulator.move_to(150, 50)


def test_initialize_applies_persisted_runtime_settings_without_gui(
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_serial_initialization(monkeypatch)
    monkeypatch.setattr(
        relative_input,
        "load_settings",
        lambda: {
            "port": "COM12",
            "baud_rate": 115200,
            "active_monitor": r"\\.\DISPLAY2",
            "typing_speed": 1.7,
            "mouse_move_duration": 0.6,
        },
    )
    monkeypatch.setattr(relative_input, "_load_tracks", lambda _path: [])
    emulator = ArduinoInputEmulator()
    monkeypatch.setattr(
        emulator,
        "list_monitors",
        lambda: [
            {
                "id": r"\\.\DISPLAY2",
                "rect": (-1920, 0, 0, 1080),
            }
        ],
    )
    monkeypatch.setattr(
        emulator,
        "refresh_windows_mouse_tuning",
        lambda **_kwargs: None,
    )

    assert emulator.initialize() is True
    assert emulator._active_monitor_id == r"\\.\DISPLAY2"
    assert emulator.get_typing_speed_factor() == pytest.approx(1.7)
    assert emulator._mouse_speed_factor == pytest.approx(0.6)
    emulator.cleanup()


def test_screph_automate_save_uses_installed_runtime_without_partial_copy():
    class _Handler:
        def __init__(self):
            self.calls: list[tuple] = []

        def _copy_guide(self, *args):
            self.calls.append(("guide", *args))

        def _generate_project_main_py(self, *args):
            self.calls.append(("main", *args))

    context = SaveContext(
        project_dir="C:/tmp/project",
        project_name="demo",
        json_path="C:/tmp/project/demo.json",
        elements=[],
        agent_guide_path="C:/fake/AGENT_INSTRUCTIONS.screph_automate.ru_RU.md",
        language_code="en_US",
    )
    handler = _Handler()

    assert InputEmulationSaveStrategy().prepare_project(context, handler) is True
    assert handler.calls == [
        (
            "guide",
            "C:/tmp/project",
            "C:/fake/AGENT_INSTRUCTIONS.screph_automate.ru_RU.md",
            "AGENT_INSTRUCTIONS.md",
        ),
        ("main", "C:/tmp/project", "demo", "en_US"),
    ]

    preview = build_save_profile_preview(
        get_default_save_profile(),
        project_name="demo",
    )
    assert "InputEmulationLibrary/" not in preview["files"]
