from types import SimpleNamespace

import pytest

from screph_input.input_devices.arduino_protocol import ArduinoInputEmulator
from screph_input.input_devices.emergency import InputEmergencyStopped
from screph_input.input_devices.errors import InputEmulationError
from screph_input.input_devices.serial_transport import WindowsSerialConnection
from tests.input_safety_test_support import assert_move_dispatch, input_dispatch_ticket, isolated_input_safety


def test_serial_move_checks_dispatch_once_per_write(monkeypatch, isolated_input_safety):
    import win32file

    writes = []
    owner = ArduinoInputEmulator()
    owner.serial = WindowsSerialConnection("COM12")
    owner.serial._handle = object()
    monkeypatch.setattr(win32file, "WriteFile", lambda _handle, packet: writes.append(packet) or (0, len(packet)))
    assert_move_dispatch(isolated_input_safety, owner, lambda: len(writes))


def test_serial_handle_is_exclusive_and_writes_have_finite_timeout(monkeypatch):
    import win32file

    closed, opened, timeouts, writes = [], [], [], []
    handle = SimpleNamespace(Close=lambda: closed.append(1))
    monkeypatch.setattr(win32file, "CreateFile", lambda *args: opened.append(args) or handle)
    monkeypatch.setattr(win32file, "GetCommState", lambda _handle: SimpleNamespace())
    monkeypatch.setattr(win32file, "SetCommState", lambda *_args: None)
    monkeypatch.setattr(win32file, "SetCommTimeouts", lambda _handle, value: timeouts.append(value))
    monkeypatch.setattr(win32file, "WriteFile", lambda _handle, packet: writes.append(packet) or (0, len(packet)))
    connection = WindowsSerialConnection("COM12")
    connection.open()
    connection.write(b"packet")
    connection.close()
    connection.close()
    assert opened[0][0] == r"\\.\COM12"
    assert opened[0][2] == 0
    assert timeouts == [(0xFFFFFFFF, 0, 0, 0, 250)]
    assert writes == [b"packet"]
    assert closed == [1]
    with pytest.raises(InputEmulationError, match="closed"):
        connection.write(b"later")


def test_partial_serial_write_is_not_retried(monkeypatch):
    import win32file

    calls = []
    connection = WindowsSerialConnection("COM12")
    connection._handle = object()
    monkeypatch.setattr(win32file, "WriteFile", lambda *_args: calls.append(1) or (0, 1))
    with pytest.raises(InputEmulationError, match="uncertain"):
        connection.write(b"packet")
    assert calls == [1]


def test_serial_write_after_the_operator_stop_reaches_no_handle(monkeypatch, isolated_input_safety):
    import win32file

    calls = []
    connection = WindowsSerialConnection("COM12")
    connection._handle = object()
    monkeypatch.setattr(win32file, "WriteFile", lambda *_args: calls.append(1) or (0, 6))
    isolated_input_safety.latch("test stop")
    with pytest.raises(InputEmergencyStopped):
        connection.write(b"packet")
    assert calls == []


def test_serial_setup_failure_closes_handle(monkeypatch):
    import win32file

    closed = []
    monkeypatch.setattr(win32file, "CreateFile", lambda *_args: SimpleNamespace(Close=lambda: closed.append(1)))
    monkeypatch.setattr(win32file, "GetCommState", lambda *_args: (_ for _ in ()).throw(OSError("disconnected")))
    connection = WindowsSerialConnection("COM12")
    with pytest.raises(OSError, match="disconnected"):
        connection.open()
    assert not connection.is_open
    assert closed == [1]
