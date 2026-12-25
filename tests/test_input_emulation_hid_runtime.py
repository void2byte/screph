from __future__ import annotations

from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket

from pathlib import Path

import json
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from screph_input import settings
from screph_input.input_devices import (
    hid_transport,
)
from screph_input.input_devices.wrapper import (
    InputEmulatorWrapper,
)


class _Backend:
    def __init__(self, name: str) -> None:
        self.name = name
        self.initialized = 0
        self.cleaned = 0

    def initialize(self) -> bool:
        self.initialized += 1
        return True

    def cleanup(self) -> None:
        self.cleaned += 1

    def identity(self) -> str:
        return self.name


class _PreparedBackend(_Backend):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.prepared = 0

    def prepare(self) -> str:
        self.prepared += 1
        return "prepared"


class _FakeHidDevice:
    def __init__(self) -> None:
        self.pending_response = b""
        self.closed = False
        self.writes: list[bytes] = []

    def open_path(self, _path) -> None:
        pass

    def set_nonblocking(self, _enabled: int) -> None:
        pass

    def write(self, data: bytes) -> int:
        self.writes.append(bytes(data))
        request = bytes(data[1:])
        response = bytearray(hid_transport.REPORT_SIZE)
        response[0] = hid_transport.RESPONSE_MAGIC
        response[1] = hid_transport.PROTOCOL_VERSION
        response[2] = request[2]
        response[3] = hid_transport.STATUS_OK
        response[4] = request[3]
        response[5] = 0x1F
        response[-1] = hid_transport._crc8(bytes(response[:-1]))
        self.pending_response = bytes(response)
        return len(data)

    def read(self, _size: int, _timeout_ms: int):
        response = self.pending_response
        self.pending_response = b""
        return list(response)

    def close(self) -> None:
        self.closed = True


class _FakeFeatureHidDevice(_FakeHidDevice):
    def __init__(self) -> None:
        super().__init__()
        # Firmware GET_REPORT returns a persistent mailbox, initialized to zero.
        self.pending_response = bytes(hid_transport.REPORT_SIZE)
        self.feature_writes: list[bytes] = []

    def send_feature_report(self, data: bytes) -> int:
        self.feature_writes.append(bytes(data))
        return super().write(data)

    def get_feature_report(self, report_id: int, _size: int):
        response = self.pending_response
        return [report_id, *response]


class _FakeHidModule:
    def __init__(
        self,
        *,
        device: _FakeHidDevice | None = None,
        usage_page: int = settings.DEFAULT_HID_USAGE_PAGE,
        usage: int = settings.DEFAULT_HID_USAGE,
        interface_number: int = 3,
    ) -> None:
        self.instance = device or _FakeHidDevice()
        self.usage_page = usage_page
        self.usage = usage
        self.interface_number = interface_number

    def enumerate(self, _vendor_id: int, _product_id: int):
        return [
            {
                "path": b"hid-path",
                "usage_page": self.usage_page,
                "usage": self.usage,
                "interface_number": self.interface_number,
                "serial_number": "bridge-1",
            }
        ]

    def device(self) -> _FakeHidDevice:
        return self.instance


def test_hid_is_the_default_mode_and_bundled_firmware_exists() -> None:
    defaults = settings.default_input_emulation_settings()

    assert defaults["connection_mode"] == settings.ARDUINO_CONNECTION_MODE_HID
    assert defaults["usb_profile"] == settings.ARDUINO_USB_PROFILE_COMPATIBLE
    assert defaults["hid_usage_page"] == 0xFF60
    assert Path(defaults["hex_file_path"]).name == "leonardo_hid_bridge.ino.hex"
    assert Path(defaults["hex_file_path"]).is_file()


def test_all_tested_usb_profiles_have_matching_bundled_firmware() -> None:
    expected = {
        settings.ARDUINO_USB_PROFILE_COMPATIBLE: (
            0x2341,
            0x8036,
            3,
            0,
            "interrupt",
            "leonardo_hid_bridge.ino.hex",
        ),
        settings.ARDUINO_USB_PROFILE_HID_ONLY: (
            0x1209,
            0x0002,
            1,
            0,
            "interrupt",
            "leonardo_hid_only.ino.hex",
        ),
        settings.ARDUINO_USB_PROFILE_INPUT_ONLY: (
            0x1209,
            0x0002,
            0,
            3,
            "feature",
            "leonardo_input_only.ino.hex",
        ),
    }

    for profile, values in expected.items():
        configured = settings.arduino_usb_profile_settings(profile)
        assert (
            configured["hid_vendor_id"],
            configured["hid_product_id"],
            configured["hid_interface_number"],
            configured["hid_control_report_id"],
            configured["hid_control_method"],
            Path(configured["hex_file_path"]).name,
        ) == values
        assert Path(configured["hex_file_path"]).is_file()


def test_legacy_settings_without_mode_migrate_to_hid_firmware(
    monkeypatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "input_emulation_settings.json"
    legacy_hex = tmp_path / "leonardo_input_emulate.ino.hex"
    target.write_text(
        json.dumps(
            {
                "INPUT_EMULATION": {
                    "port": "COM12",
                    "active_monitor": "all",
                    "baud_rate": 115200,
                    "typing_speed": 1.0,
                    "mouse_move_duration": 1.0,
                    "hex_file_path": str(legacy_hex),
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    loaded = settings.load_input_emulation_settings(allow_missing=False)

    assert loaded["connection_mode"] == settings.ARDUINO_CONNECTION_MODE_HID
    assert Path(loaded["hex_file_path"]).name == "leonardo_hid_bridge.ino.hex"


def test_partial_input_only_profile_settings_expand_to_feature_transport(
    monkeypatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "input_emulation_settings.json"
    target.write_text(
        json.dumps(
            {
                "INPUT_EMULATION": {
                    "usb_profile": settings.ARDUINO_USB_PROFILE_INPUT_ONLY
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "settings_file_path", lambda: target)

    loaded = settings.load_input_emulation_settings(allow_missing=False)

    assert loaded["hid_vendor_id"] == 0x1209
    assert loaded["hid_product_id"] == 0x0002
    assert loaded["hid_usage_page"] == 0x0001
    assert loaded["hid_usage"] == 0x0006
    assert loaded["hid_interface_number"] == 0
    assert loaded["hid_control_report_id"] == 3
    assert loaded["hid_control_method"] == "feature"
    assert Path(loaded["hex_file_path"]).name == "leonardo_input_only.ino.hex"


def test_wrapper_switches_between_separate_hid_and_serial_backends(
    monkeypatch,
) -> None:
    hid_backend = _Backend("hid")
    serial_backend = _Backend("serial")
    wrapper = InputEmulatorWrapper(
        hid_backend=hid_backend,
        serial_backend=serial_backend,
    )
    monkeypatch.setattr(
        "screph_input.input_devices.wrapper.load_input_emulation_settings",
        lambda allow_missing: {"connection_mode": "hid"},
    )

    assert wrapper.identity() == "hid"
    assert wrapper.initialize() is True
    wrapper.set_connection_mode("serial")
    assert hid_backend.cleaned == 1
    assert wrapper.identity() == "serial"


def test_wrapper_prepares_signed_virtual_hid_mode_on_explicit_selection() -> None:
    hid_backend = _Backend("hid")
    serial_backend = _Backend("serial")
    faker_backend = _PreparedBackend("faker_input")
    wrapper = InputEmulatorWrapper(
        hid_backend=hid_backend,
        serial_backend=serial_backend,
        faker_input_backend=faker_backend,
    )

    result = wrapper.prepare_connection_mode(settings.INPUT_CONNECTION_MODE_FAKER_INPUT)

    assert result == "prepared"
    assert wrapper.identity() == "faker_input"
    assert faker_backend.prepared == 1


def test_hid_transport_performs_hello_command_ack_and_release(monkeypatch) -> None:
    fake_hid = _FakeHidModule()
    monkeypatch.setattr(hid_transport, "_load_hid_module", lambda: fake_hid)
    selector = hid_transport.HidDeviceSelector(
        vendor_id=settings.DEFAULT_HID_VENDOR_ID,
        product_id=settings.DEFAULT_HID_PRODUCT_ID,
        usage_page=settings.DEFAULT_HID_USAGE_PAGE,
        usage=settings.DEFAULT_HID_USAGE,
        serial_number="bridge-1",
    )
    transport = hid_transport.HidCommandTransport(selector)

    transport.open()
    transport._stop_heartbeat()
    transport.send_command(4, key=ord("a"))
    transport.close()

    commands = [report[4] for report in fake_hid.instance.writes]
    assert commands == [
        hid_transport.COMMAND_HELLO,
        4,
        hid_transport.COMMAND_RELEASE_ALL,
    ]
    assert fake_hid.instance.closed is True


def test_hid_transport_supports_feature_report_control(monkeypatch) -> None:
    device = _FakeFeatureHidDevice()
    fake_hid = _FakeHidModule(
        device=device,
        usage_page=0x0001,
        usage=0x0006,
        interface_number=0,
    )
    monkeypatch.setattr(hid_transport, "_load_hid_module", lambda: fake_hid)
    selector = hid_transport.HidDeviceSelector(
        vendor_id=settings.PRIVATE_TEST_HID_VENDOR_ID,
        product_id=settings.PRIVATE_TEST_HID_PRODUCT_ID,
        usage_page=0x0001,
        usage=0x0006,
        interface_number=0,
        control_report_id=3,
        control_method="feature",
    )
    transport = hid_transport.HidCommandTransport(selector)

    transport.open()
    transport._stop_heartbeat()
    transport.send_command(4, key=ord("a"))
    transport.close()

    assert [report[0] for report in device.feature_writes] == [3, 3, 3]
    assert [report[4] for report in device.feature_writes] == [
        hid_transport.COMMAND_HELLO,
        4,
        hid_transport.COMMAND_RELEASE_ALL,
    ]
    assert device.closed is True


def _test_transport():
    return hid_transport.HidCommandTransport(hid_transport.HidDeviceSelector(
        vendor_id=settings.DEFAULT_HID_VENDOR_ID, product_id=settings.DEFAULT_HID_PRODUCT_ID,
        usage_page=settings.DEFAULT_HID_USAGE_PAGE, usage=settings.DEFAULT_HID_USAGE,
    ))


def test_hid_close_waits_for_native_read_and_rejects_new_input():
    entered, release = threading.Event(), threading.Event()

    class Device(_FakeHidDevice):
        def read(self, size, timeout):
            entered.set()
            assert release.wait(3)
            assert not self.closed
            return super().read(size, timeout)

    device = Device()
    transport = _test_transport()
    transport._device = device
    with ThreadPoolExecutor(max_workers=2) as executor:
        from contextvars import copy_context
        sending = executor.submit(copy_context().run, transport.send_command, 4, key=ord('a'))
        assert entered.wait(2)
        closing = executor.submit(transport.close, send_release=False)
        try:
            assert transport._heartbeat_stop.wait(2)
            assert not device.closed
            with pytest.raises(hid_transport.HidTransportError, match='closing'):
                transport.send_command(4, key=ord('b'))
        finally:
            release.set()
        sending.result(timeout=2)
        closing.result(timeout=2)
    assert device.closed and not transport.is_open
    assert len(device.writes) == 1


def test_failed_bootloader_and_release_retain_device_until_cleanup(monkeypatch):
    device = _FakeHidDevice()
    transport = _test_transport()
    transport._device = device

    def reject(*args, **kwargs):
        raise hid_transport.HidTransportError('boot ACK lost')

    monkeypatch.setattr(transport, '_exchange', reject)
    with pytest.raises(hid_transport.HidTransportError, match='boot ACK lost'):
        transport.enter_bootloader()
    assert not device.closed and transport._device is device and transport.is_closing
    monkeypatch.setattr(transport, '_exchange', lambda *args, **kwargs: b'')
    transport.close()
    assert device.closed and not transport.is_open


def test_concurrent_hid_open_owns_one_device_and_heartbeat(monkeypatch):
    fake = _FakeHidModule()
    real_device = fake.device
    created = []
    entered, release, second_device = threading.Event(), threading.Event(), threading.Event()

    def device():
        created.append(True)
        if len(created) == 1:
            entered.set()
            assert release.wait(3)
        else:
            second_device.set()
        return real_device()

    monkeypatch.setattr(fake, 'device', device)
    monkeypatch.setattr(hid_transport, '_load_hid_module', lambda: fake)
    transport = _test_transport()
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(transport.open)]
            assert entered.wait(2)
            futures.append(executor.submit(transport.open))
            try:
                assert not second_device.wait(0.1)
            finally:
                release.set()
            for future in futures:
                future.result(timeout=3)
        heartbeat = transport._heartbeat_thread
        assert len(created) == 1 and heartbeat is not None and heartbeat.is_alive()
    finally:
        transport.close()
    assert not heartbeat.is_alive()


@pytest.mark.parametrize('command,timeout', [(256, 500), (-1, 500), (4, 0), (4, -1)])
def test_invalid_hid_command_is_rejected_before_native_write(command, timeout):
    transport = _test_transport()
    device = _FakeHidDevice()
    transport._device = device
    with pytest.raises(hid_transport.HidTransportError):
        transport.send_command(command, timeout_ms=timeout)
    assert not device.writes
    transport.close(send_release=False)
