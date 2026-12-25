"""Platform-selected, bounded serial writes without Qt or input side effects."""

from __future__ import annotations

import re
import sys

from .errors import InputEmulationError


def available_ports() -> list[dict[str, str]]:
    """Enumerate endpoints without opening a port."""
    if sys.platform.startswith("linux"):
        from .linux_serial import available_ports as linux_ports
        return linux_ports()
    if sys.platform != "win32":
        raise InputEmulationError(f"Serial input is unsupported on {sys.platform}")
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
    except FileNotFoundError:
        return []
    ports = set()
    with key:
        count = winreg.QueryInfoKey(key)[1]
        for index in range(count):
            _name, value, kind = winreg.EnumValue(key, index)
            if kind == winreg.REG_SZ and re.fullmatch(r"COM[1-9][0-9]*", value, re.I):
                ports.add(value.upper())
    return [{"port": port} for port in sorted(ports, key=lambda value: int(value[3:]))]


def serial_connection(port: str):
    if sys.platform == "win32":
        return WindowsSerialConnection(port)
    if sys.platform.startswith("linux"):
        from .linux_serial import LinuxSerialConnection
        return LinuxSerialConnection(port)
    raise InputEmulationError(f"Serial input is unsupported on {sys.platform}")


def serial_port_identity(port: str, *, platform_name: str | None = None) -> str:
    """Windows COM identifiers ignore case; Linux device paths are exact."""
    return port.casefold() if (platform_name or sys.platform) == "win32" else port


class WindowsSerialConnection:
    """Exclusive 115200/8N1 connection; the action owner serializes its calls."""

    def __init__(self, port: str):
        if not re.fullmatch(r"COM[1-9][0-9]*", port, re.I):
            raise InputEmulationError(f"Invalid Windows serial port: {port!r}")
        self.port = port.upper()
        self._handle = None

    @property
    def is_open(self) -> bool:
        return self._handle is not None

    def open(self) -> None:
        import win32con
        import win32file

        if self.is_open:
            return
        handle = win32file.CreateFile(
            "\\\\.\\" + self.port,
            win32con.GENERIC_READ | win32con.GENERIC_WRITE,
            0, None, win32con.OPEN_EXISTING, 0, None,
        )
        try:
            state = win32file.GetCommState(handle)
            state.BaudRate, state.ByteSize, state.Parity, state.StopBits = 115200, 8, 0, 0
            state.fBinary, state.fParity = 1, 0
            state.fOutxCtsFlow = state.fOutxDsrFlow = state.fDsrSensitivity = 0
            state.fDtrControl = state.fRtsControl = 0
            state.fOutX = state.fInX = state.fErrorChar = state.fNull = state.fAbortOnError = 0
            state.fTXContinueOnXoff = 1
            win32file.SetCommState(handle, state)
            # No unbounded flush/read. Synchronous writes have a 250 ms timeout.
            win32file.SetCommTimeouts(handle, (0xFFFFFFFF, 0, 0, 0, 250))
        except BaseException:
            handle.Close()
            raise
        self._handle = handle

    def write(self, packet: bytes) -> None:
        import win32file

        if self._handle is None:
            raise InputEmulationError("Serial connection is closed")
        if len(packet) < 2 or packet[1] not in (5, 7):
            from .emergency import check_input_dispatch
            check_input_dispatch()
        error, written = win32file.WriteFile(self._handle, packet)
        if error or written != len(packet):
            raise InputEmulationError(
                f"Serial write outcome is uncertain: code={error}, bytes={written}/{len(packet)}"
            )

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            handle.Close()
