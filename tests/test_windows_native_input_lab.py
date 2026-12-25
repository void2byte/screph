from __future__ import annotations

from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from screph_input.windows_native.backends import (  # noqa: E402, E501
    BACKEND_PS2_FILTER,
    BACKEND_SEND_INPUT,
    BACKEND_VHF,
    BackendProbe,
    DriverInputBackend,
    Win32InputApi,
    Win32SendInputBackend,
)
from screph_input.windows_native.driver_transport import (
    ACK_PACKET, COMMAND_PACKET, PROTOCOL_MAGIC, PROTOCOL_VERSION, DriverCommand, DriverTransport, Ps2FilterTransportPair,
)
from screph_input.windows_native.faker_input import (  # noqa: E402, E501
    FAKER_INPUT_MSI_SHA256,
    FakerInputDeploymentManager,
    bundled_faker_input_msi,
    probe_faker_input_package,
)
from screph_input.windows_native.faker_input_transport import (
    CONTROL_REPORT_SIZE, FakerInputError, FakerInputProbe, FakerInputTransport, hid_key_spec,
)
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.windows_native.lab import (  # noqa: E402, E501
    WindowsNativeInputLabWindow,
)


class FakeApi:
    def __init__(self) -> None:
        self.mouse_events: list[tuple[int, int, int, int]] = []
        self.key_events: list[tuple[int, bool, bool]] = []
        self.cursor = (0, 0)

    def cursor_position(self) -> tuple[int, int]:
        return self.cursor

    def virtual_screen(self) -> tuple[int, int, int, int]:
        return (-1920, 0, 3840, 1080)

    def send_mouse(self, dx: int, dy: int, data: int, flags: int) -> None:
        self.mouse_events.append((dx, dy, data, flags))

    def send_key(self, scan_code: int, *, key_up: bool, extended: bool) -> None:
        self.key_events.append((scan_code, key_up, extended))

    def vk_key_scan(self, character: str) -> int:
        mapping = {
            "a": 0x0041,
            "A": 0x0141,
            "1": 0x0031,
            " ": 0x0020,
            "b": 0x0042,
            "c": 0x0043,
        }
        return mapping.get(character, -1)

    def scan_for_vk(self, virtual_key: int) -> tuple[int, bool]:
        mapping = {
            0x10: (0x2A, False),
            0x20: (0x39, False),
            0x31: (0x02, False),
            0x41: (0x1E, False),
            0x42: (0x30, False),
            0x43: (0x2E, False),
        }
        return mapping[virtual_key]

    def is_admin(self) -> bool:
        return False


class LoopbackDriverTransport(DriverTransport):
    def __init__(self) -> None:
        super().__init__(r"\\.\Loopback")
        self.handle = 1
        self.requests: list[bytes] = []

    def _device_io_control(self, request: bytes, output_size: int) -> bytes:
        assert output_size == ACK_PACKET.size
        self.requests.append(request)
        magic, version, command, sequence, *_arguments = COMMAND_PACKET.unpack(request)
        return ACK_PACKET.pack(magic, version, command, sequence, 0)

    def close(self) -> None:
        self.handle = None


class FakeTransport:
    def __init__(self) -> None:
        self.commands: list[tuple[DriverCommand, tuple[int, ...]]] = []
        self.opened = False

    def open(self) -> None:
        self.opened = True

    def close(self) -> None:
        self.opened = False

    def command(self, command: DriverCommand, *arguments: int) -> None:
        self.commands.append((command, arguments))

    def probe(self) -> tuple[bool, str]:
        return True, "fake driver ready"


class FakeFakerHidApi:
    def __init__(self) -> None:
        self.path = r"\\?\hid#vid_fe0f&pid_00ff&col05#test"
        self.opened: list[str] = []
        self.closed: list[int] = []
        self.writes: list[bytes] = []

    def enumerate_control_paths(self) -> list[str]:
        return [self.path]

    def open_path(self, path: str) -> int:
        self.opened.append(path)
        return 41

    def close(self, handle: int) -> None:
        self.closed.append(handle)

    def write(self, handle: int, data: bytes) -> None:
        assert handle == 41
        self.writes.append(bytes(data))


class FakeElevatedRunner:
    def __init__(self, on_run=None, exit_code: int = 0) -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self.on_run = on_run
        self.exit_code = exit_code

    def run(self, executable: str, arguments: list[str]) -> int:
        self.calls.append((executable, list(arguments)))
        if self.on_run is not None:
            self.on_run()
        return self.exit_code


class FakeBackend:
    def __init__(self, backend_id: str) -> None:
        self.backend_id = backend_id
        self.display_name = backend_id
        self.initialized = False
        self.stop_calls = 0
        self.cleanup_calls = 0
        self.cursor = (0, 0)
        self.typed: list[str] = []

    def probe(self) -> BackendProbe:
        return BackendProbe(
            self.backend_id,
            self.display_name,
            True,
            self.initialized,
            "fake ready",
        )

    def initialize(self) -> bool:
        self.initialized = True
        return True

    def cleanup(self) -> None:
        self.cleanup_calls += 1
        self.initialized = False

    def stop_input(self) -> bool:
        self.stop_calls += 1
        return True

    def move_to(self, x: int, y: int) -> bool:
        self.cursor = (x, y)
        return True

    def get_cursor_position(self) -> tuple[int, int]:
        return self.cursor

    def mouse_press(self, _button: str) -> bool:
        return True

    def mouse_release(self, _button: str) -> bool:
        return True

    def scroll(self, _vertical: int = 0, _horizontal: int = 0) -> bool:
        return True

    def validate_text(self, text: str) -> None:
        text.encode("ascii")

    def key_press_with_delay(self, key: str, _delay_ms: int = 100) -> bool:
        self.typed.append(key)
        return True


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _process_until(predicate, timeout: float = 2.0) -> None:
    app = _app()
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert predicate()


def test_sendinput_backend_uses_virtual_desktop_and_scan_codes() -> None:
    api = FakeApi()
    backend = Win32SendInputBackend(api)

    assert backend.move_to(0, 540)
    dx, dy, data, flags = api.mouse_events[-1]
    assert 32760 <= dx <= 32780
    assert 32790 <= dy <= 32810
    assert data == 0
    assert flags & Win32InputApi.MOUSEEVENTF_ABSOLUTE
    assert flags & Win32InputApi.MOUSEEVENTF_VIRTUALDESK

    assert backend.key_press_with_delay("A", 0)
    assert api.key_events == [
        (0x2A, False, False),
        (0x1E, False, False),
        (0x1E, True, False),
        (0x2A, True, False),
    ]


def test_sendinput_backend_rejects_unmappable_text() -> None:
    backend = Win32SendInputBackend(FakeApi())
    try:
        backend.validate_text("aЖ")
    except Exception as exc:
        assert "index 1" in str(exc)
    else:
        raise AssertionError("unmappable character was accepted")


def test_faker_input_transport_emits_hid_keyboard_and_mouse_reports() -> None:
    api = FakeFakerHidApi()
    transport = FakerInputTransport(api)

    transport.open()
    transport.key_down("A")
    transport.key_up("A")
    transport.mouse_button("left", True)
    transport.move_relative(5, -3)
    transport.scroll(-1, 1)
    transport.release_all()
    transport.close(send_release=False)

    assert all(len(packet) == CONTROL_REPORT_SIZE for packet in api.writes)
    assert all(packet[0] == 0x40 for packet in api.writes)
    key_down = api.writes[0]
    assert key_down[1] == 9
    assert key_down[2:11] == bytes([0x01, 0x02, 0x00, 0x04, 0, 0, 0, 0, 0])
    key_up = api.writes[1]
    assert key_up[2:11] == bytes([0x01, 0x00, 0x00, 0, 0, 0, 0, 0, 0])
    assert api.writes[2][2:10] == bytes([0x03, 0x01, 0, 0, 0, 0, 0, 0])
    assert api.writes[3][2:10] == bytes([0x03, 0x01, 5, 0, 0xFD, 0xFF, 0, 0])
    assert api.writes[4][2:10] == bytes([0x03, 0x01, 0, 0, 0, 0, 0xFF, 1])
    assert api.closed == [41]


def test_faker_input_key_mapping_matches_usb_hid_boot_keyboard() -> None:
    assert hid_key_spec("a")[1].usage == 0x04
    assert hid_key_spec("A")[1].required_modifiers == 0x02
    assert hid_key_spec("enter")[1].usage == 0x28
    assert hid_key_spec("left")[1].usage == 0x50
    assert hid_key_spec("f12")[1].usage == 0x45


def test_bundled_faker_input_package_is_hash_pinned_and_vendor_checked() -> None:
    package_path = bundled_faker_input_msi()
    digest = __import__("hashlib").sha256(package_path.read_bytes()).hexdigest()

    assert digest == FAKER_INPUT_MSI_SHA256
    probe = probe_faker_input_package(
        signature_verifier=lambda _path: (
            True,
            "Valid",
            "CN=Ryodigi Solutions LLC, C=US",
        )
    )
    assert probe.complete
    assert probe.hash_valid
    assert probe.signature_valid


def test_faker_input_deployment_uses_one_quiet_elevated_msi_install() -> None:
    state = {"ready": False}

    def probe() -> FakerInputProbe:
        return FakerInputProbe(state["ready"], "ready" if state["ready"] else "missing")

    runner = FakeElevatedRunner(lambda: state.__setitem__("ready", True))
    deployment = FakerInputDeploymentManager(
        bundled_faker_input_msi(),
        signature_verifier=lambda _path: (
            True,
            "Valid",
            "CN=Ryodigi Solutions LLC, C=US",
        ),
        driver_probe=probe,
        elevated_runner=runner,
        poll_timeout_seconds=0,
    )

    result = deployment.install_if_needed()

    assert result.installed and result.ready and not result.reboot_required
    assert len(runner.calls) == 1
    executable, arguments = runner.calls[0]
    assert executable == "msiexec.exe"
    assert arguments[0] == "/i"
    assert arguments[-2:] == ["/qn", "/norestart"]


def test_faker_input_deployment_rejects_untrusted_signature() -> None:
    deployment = FakerInputDeploymentManager(
        bundled_faker_input_msi(),
        signature_verifier=lambda _path: (False, "NotTrusted", "Unknown"),
        driver_probe=lambda: FakerInputProbe(False, "missing"),
        elevated_runner=FakeElevatedRunner(),
        poll_timeout_seconds=0,
    )

    try:
        deployment.install_if_needed()
    except FakerInputError as exc:
        assert "not trusted" in str(exc).lower()
    else:
        raise AssertionError("untrusted FakerInput package was accepted")


def test_driver_transport_packet_and_ack_contract() -> None:
    transport = LoopbackDriverTransport()
    transport.command(DriverCommand.MOVE_RELATIVE, 10, -4)

    assert len(transport.requests) == 1
    values = COMMAND_PACKET.unpack(transport.requests[0])
    assert values == (
        PROTOCOL_MAGIC,
        PROTOCOL_VERSION,
        DriverCommand.MOVE_RELATIVE,
        1,
        10,
        -4,
        0,
        0,
    )


def test_ps2_filter_driver_source_matches_host_protocol() -> None:
    driver_root = (
        Path(__file__).resolve().parents[1]
        / "screph_input"
        / "windows_native"
        / "native_driver"
    )
    protocol = (driver_root / "screph_input_protocol.h").read_text(
        encoding="utf-8"
    )
    ps2_root = driver_root / "ps2_filter"
    source = "\n".join((ps2_root / name).read_text(encoding="utf-8") for name in (
        "screph_ps2_filter.c", "screph_ps2_core.h",
    ))
    keyboard_inf = (ps2_root / "screph_ps2_keyboard.inx").read_text(
        encoding="utf-8"
    )
    mouse_inf = (ps2_root / "screph_ps2_mouse.inx").read_text(encoding="utf-8")

    assert COMMAND_PACKET.size == 28
    assert ACK_PACKET.size == 16
    for command in DriverCommand:
        c_name = {
            DriverCommand.PING: "ScrephInputPing",
            DriverCommand.MOVE_RELATIVE: "ScrephInputMoveRelative",
            DriverCommand.MOUSE_BUTTON: "ScrephInputMouseButton",
            DriverCommand.MOUSE_WHEEL: "ScrephInputMouseWheel",
            DriverCommand.KEY_SCAN: "ScrephInputKeyScan",
            DriverCommand.RELEASE_ALL: "ScrephInputReleaseAll",
        }[command]
        assert f"{c_name} = {int(command)}" in protocol
        assert c_name in source

    assert "ACPI\\FUJ0300" in keyboard_inf
    assert "ACPI\\ETD0D12" in mouse_inf
    assert "FilterPosition=Upper" in keyboard_inf
    assert "FilterPosition=Upper" in mouse_inf
    assert r"\\DosDevices\\ScrephPs2Keyboard" in (
        ps2_root / "screph_ps2_filter.h"
    ).read_text(encoding="utf-8")
    assert r"\\DosDevices\\ScrephPs2Mouse" in (
        ps2_root / "screph_ps2_filter.h"
    ).read_text(encoding="utf-8")


def test_driver_backend_splits_relative_motion_and_releases_keys() -> None:
    api = FakeApi()
    transport = FakeTransport()
    backend = DriverInputBackend(
        BACKEND_PS2_FILTER,
        "test",
        r"\\.\test",
        transport=transport,
        api=api,
    )

    backend.move_to(300, -130)
    movement = [
        arguments
        for command, arguments in transport.commands
        if command == DriverCommand.MOVE_RELATIVE
    ]
    assert len(movement) == 3
    assert sum(step[0] for step in movement) == 300
    assert sum(step[1] for step in movement) == -130
    assert all(abs(step[0]) <= 127 and abs(step[1]) <= 127 for step in movement)

    backend.key_press_with_delay("A", 0)
    key_states = [
        arguments
        for command, arguments in transport.commands
        if command == DriverCommand.KEY_SCAN
    ]
    assert key_states == [
        (0x2A, 0, 1),
        (0x1E, 0, 1),
        (0x1E, 0, 0),
        (0x2A, 0, 0),
    ]


def test_ps2_filter_pair_routes_keyboard_and_mouse_commands() -> None:
    keyboard = FakeTransport()
    mouse = FakeTransport()
    pair = Ps2FilterTransportPair(keyboard, mouse)

    pair.open()
    pair.command(DriverCommand.PING)
    pair.command(DriverCommand.KEY_SCAN, 0x1E, 0, 1)
    pair.command(DriverCommand.MOVE_RELATIVE, 10, -4)
    pair.command(DriverCommand.MOUSE_BUTTON, 1, 1)
    pair.command(DriverCommand.MOUSE_WHEEL, -1, 0)
    pair.command(DriverCommand.RELEASE_ALL)
    pair.close()

    assert keyboard.commands == [
        (DriverCommand.PING, ()),
        (DriverCommand.KEY_SCAN, (0x1E, 0, 1)),
        (DriverCommand.RELEASE_ALL, ()),
    ]
    assert mouse.commands == [
        (DriverCommand.PING, ()),
        (DriverCommand.MOVE_RELATIVE, (10, -4)),
        (DriverCommand.MOUSE_BUTTON, (1, 1)),
        (DriverCommand.MOUSE_WHEEL, (-1, 0)),
        (DriverCommand.RELEASE_ALL, ()),
    ]
    assert keyboard.opened is False
    assert mouse.opened is False


def test_native_lab_is_guarded_and_runs_fake_backend(tmp_path: Path) -> None:
    _app()
    fake_backends = {
        backend_id: FakeBackend(backend_id)
        for backend_id in (BACKEND_SEND_INPUT, BACKEND_VHF, BACKEND_PS2_FILTER)
    }
    log_path = tmp_path / "native-lab.jsonl"
    window = WindowsNativeInputLabWindow(log_path, backends=fake_backends)
    window.show()

    assert window.current_backend_id() == BACKEND_SEND_INPUT
    assert not window.move_button.isEnabled()
    window._connect_backend()
    _process_until(lambda: not window._workers)
    assert fake_backends[BACKEND_SEND_INPUT].initialized

    window.arm_checkbox.setChecked(True)
    assert window.move_button.isEnabled()
    window.test_text.setText("abc 1")
    window._type_test()
    _process_until(
        lambda: fake_backends[BACKEND_SEND_INPUT].typed == list("abc 1")
        and not window._workers
    )
    window.target.event_captured.emit("key_press", {"target": "keyboard"})

    window.close()
    _app().processEvents()
    records = [
        json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    events = [record["event"] for record in records]
    assert "session_started" in events
    assert "action_succeeded" in events
    assert "key_press" in events
    assert "session_stopping" in events
    assert all(backend.stop_calls >= 1 for backend in fake_backends.values())


def test_lab_queued_action_keeps_old_generation_and_release_owner(tmp_path, monkeypatch, isolated_input_safety):
    from screph_input.input_devices import emergency
    _app()
    backends = {BACKEND_SEND_INPUT: FakeBackend(BACKEND_SEND_INPUT)}
    window = WindowsNativeInputLabWindow(tmp_path / "queued-lab.jsonl", backends=backends)
    queued, effects = [], []
    monkeypatch.setattr(window.thread_pool, "start", queued.append)
    window.arm_checkbox.setChecked(True)
    window._run_action("move", lambda: effects.append("effect"))
    assert len(queued) == 1
    owner = isolated_input_safety
    owner.latch("test panic")
    owner.service_latch()
    owner._worker.join(1)
    assert owner.status().release_status == "confirmed"
    assert backends[BACKEND_SEND_INPUT].stop_calls == 1
    dialog = owner.describe_dialog()
    owner.resolve_dialog(dialog_id=dialog["dialog_id"], generation=dialog["generation"], button="continue")
    queued[0].run()
    _app().processEvents()
    assert effects == []
    assert not window._workers
    window.close()
    _app().processEvents()
