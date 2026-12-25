"""Driver protocol, watchdog lease and exact native-handle ownership."""

from __future__ import annotations

import ctypes
import struct
import sys
import threading
from ctypes import wintypes
from enum import IntEnum
from typing import Any


class BackendError(RuntimeError):
    """A native input operation failed or its cleanup remains unconfirmed."""


class DriverCommand(IntEnum):
    PING = 1
    MOVE_RELATIVE = 2
    MOUSE_BUTTON = 3
    MOUSE_WHEEL = 4
    KEY_SCAN = 5
    RELEASE_ALL = 6


PROTOCOL_MAGIC = 0x31564953
PROTOCOL_VERSION = 1
COMMAND_PACKET = struct.Struct("<IHHIiiii")
ACK_PACKET = struct.Struct("<IHHIi")
HEARTBEAT_INTERVAL_SECONDS = 0.5


def _owned_error(owner: Any, message: str) -> BackendError:
    error = BackendError(message)
    error.cleanup_owner = owner
    return error


class DriverTransport:
    """Serialize native I/O without reopening from command or late cleanup."""

    FILE_DEVICE_UNKNOWN = 0x00000022
    METHOD_BUFFERED = 0
    FILE_READ_DATA = 0x0001
    FILE_WRITE_DATA = 0x0002
    IOCTL_FUNCTION = 0x800
    IOCTL_INPUT_COMMAND = (
        FILE_DEVICE_UNKNOWN << 16
        | (FILE_READ_DATA | FILE_WRITE_DATA) << 14
        | IOCTL_FUNCTION << 2
        | METHOD_BUFFERED
    )
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3

    def __init__(self, device_path: str, kernel32: Any | None = None) -> None:
        self.device_path = device_path
        self.kernel32 = kernel32
        self.handle: int | None = None
        self._sequence = 0
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._closing = False
        self._closed_proven = False
        self._opening = False
        self._writing = False
        self._closing_native = False
        self._close_error: BaseException | None = None
        self._close_generation = 0
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._heartbeat_error: Exception | None = None

    @property
    def cleanup_complete(self) -> bool:
        with self._state_lock:
            return (self._closed_proven and self.handle is None
                    and not self._opening and not self._writing
                    and not self._closing_native
                    and self._close_error is None
                    and (self._heartbeat_thread is None or not self._heartbeat_thread.is_alive()))

    @property
    def is_open(self) -> bool:
        with self._state_lock:
            return self.handle is not None and not self._closing

    def _heartbeat_loop(self, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_INTERVAL_SECONDS):
            # A probe/close can own the recursive I/O lock. Never leave a
            # heartbeat waiting indefinitely for that owner during shutdown.
            while not stop.is_set():
                if not self._lock.acquire(timeout=0.05):
                    continue
                try:
                    if stop.is_set():
                        return
                    self.command(DriverCommand.PING)
                except Exception as error:
                    with self._state_lock:
                        if not self._closing:
                            self._heartbeat_error = error
                    return
                finally:
                    self._lock.release()
                break

    def _start_heartbeat(self) -> None:
        if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
            raise _owned_error(self, "Previous driver heartbeat is still running")
        self._heartbeat_error = None
        stop = threading.Event()
        self._heartbeat_stop = stop
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, args=(stop,), name="input-driver-heartbeat", daemon=True,
        )
        self._heartbeat_thread.start()

    @staticmethod
    def _invalid_handle() -> int:
        return ctypes.c_void_p(-1).value

    def _ensure_kernel32(self) -> Any:
        if self.kernel32 is not None:
            return self.kernel32
        if sys.platform != "win32":
            raise BackendError("Driver transport is available only on Windows")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        )
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.DeviceIoControl.argtypes = (
            wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        )
        kernel32.DeviceIoControl.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        self.kernel32 = kernel32
        return kernel32

    def open(self) -> None:
        with self._state_lock:
            generation = self._close_generation
            if self._closing and not self.cleanup_complete:
                raise _owned_error(self, "Driver transport cleanup is pending")
        with self._lock:
            with self._state_lock:
                if generation != self._close_generation:
                    raise _owned_error(self, "Driver open was superseded by close")
                if self._closing:
                    if not self.cleanup_complete:
                        raise _owned_error(self, "Driver transport cleanup is pending")
                    self._closing = False
                    self._closed_proven = False
                if self._opening or self._writing or self._closing_native:
                    raise _owned_error(self, "Driver transport native I/O is active")
                if self.handle is not None:
                    return
                self._opening = True
            try:
                handle = self._ensure_kernel32().CreateFileW(
                    self.device_path, self.GENERIC_READ | self.GENERIC_WRITE,
                    0, None, self.OPEN_EXISTING, 0, None,
                )
                handle_value = int(handle) if handle is not None else 0
                if handle_value in (0, self._invalid_handle()):
                    error = ctypes.get_last_error()
                    raise BackendError(
                        f"Cannot open {self.device_path}: {ctypes.FormatError(error)} ({error})"
                    )
                with self._state_lock:
                    self.handle = handle_value
                    if self._closing:
                        raise _owned_error(self, "Driver close was requested during open")
                    self._start_heartbeat()
            finally:
                with self._state_lock:
                    self._opening = False

    def close(self) -> None:
        # Revocation cannot wait for an in-flight DeviceIoControl/CreateFileW.
        with self._state_lock:
            self._closing = True
            self._close_generation += 1
            self._heartbeat_stop.set()
        with self._lock:
            heartbeat = self._heartbeat_thread
            if heartbeat is not None and heartbeat is not threading.current_thread():
                heartbeat.join(timeout=1.0)
                if heartbeat.is_alive():
                    raise _owned_error(self, "Driver heartbeat cleanup is still pending")
                self._heartbeat_thread = None
            with self._state_lock:
                if self._opening or self._writing or self._closing_native:
                    raise _owned_error(self, "Driver cleanup is pending while native I/O is active")
                if self._close_error is not None:
                    raise self._close_error
                handle = self.handle
                if handle is None:
                    self._closed_proven = True
                    return
                self._closing_native = True
            try:
                if not self._ensure_kernel32().CloseHandle(handle):
                    raise BackendError("Driver CloseHandle returned FALSE; release is unconfirmed")
            except BaseException as error:
                error.cleanup_owner = self
                with self._state_lock:
                    self._close_error = error
                raise
            finally:
                with self._state_lock:
                    self._closing_native = False
            with self._state_lock:
                self.handle = None
                self._closed_proven = True

    def probe(self) -> tuple[bool, str]:
        # Keep temporary ownership atomic with respect to another caller's open.
        with self._lock:
            with self._state_lock:
                temporary = self.handle is None
            try:
                self.open()
                self.command(DriverCommand.PING)
            except Exception as error:
                if getattr(error, "cleanup_owner", None) is not None:
                    raise
                return False, str(error)
            finally:
                if temporary:
                    self.close()
            return True, f"Control device {self.device_path} responded to protocol v1"

    def command(self, command: DriverCommand, *arguments: int) -> None:
        command = DriverCommand(command)
        if len(arguments) > 4 or any(isinstance(value, bool) or not isinstance(value, int)
                                     or not -(2 ** 31) <= value < 2 ** 31 for value in arguments):
            raise BackendError("Driver command requires at most four signed 32-bit integers")
        with self._lock:
            with self._state_lock:
                if self._closing or self.handle is None or self._opening or self._writing:
                    raise _owned_error(self, "Driver transport is closed or native I/O is active")
                if self._heartbeat_error is not None and command != DriverCommand.RELEASE_ALL:
                    raise _owned_error(self, f"Driver watchdog lease failed: {self._heartbeat_error}")
                self._writing = True
                self._sequence = (self._sequence + 1) & 0xFFFFFFFF
                sequence = self._sequence
            try:
                padded = arguments + (0,) * (4 - len(arguments))
                request = COMMAND_PACKET.pack(
                    PROTOCOL_MAGIC, PROTOCOL_VERSION, int(command), sequence, *padded,
                )
                releasing = (command == DriverCommand.RELEASE_ALL or
                    command == DriverCommand.KEY_SCAN and len(arguments) >= 3 and arguments[2] == 0 or
                    command == DriverCommand.MOUSE_BUTTON and len(arguments) >= 2 and arguments[1] == 0)
                if command != DriverCommand.PING and not releasing:
                    from screph_input.input_devices.emergency import check_input_dispatch
                    check_input_dispatch()
                response = self._device_io_control(request, ACK_PACKET.size)
                if len(response) != ACK_PACKET.size:
                    raise BackendError(
                        f"Driver returned {len(response)} ACK bytes, expected {ACK_PACKET.size}"
                    )
                magic, version, echoed_command, echoed_sequence, status = ACK_PACKET.unpack(response)
                if (magic != PROTOCOL_MAGIC or version != PROTOCOL_VERSION
                        or echoed_command != int(command) or echoed_sequence != sequence):
                    raise BackendError("Driver returned an invalid or stale protocol ACK")
                if status != 0:
                    raise BackendError(
                        f"Driver rejected {command.name} with NTSTATUS 0x{status & 0xFFFFFFFF:08X}"
                    )
            finally:
                with self._state_lock:
                    self._writing = False

    def _device_io_control(self, request: bytes, output_size: int) -> bytes:
        input_buffer = ctypes.create_string_buffer(request)
        output_buffer = ctypes.create_string_buffer(output_size)
        returned = wintypes.DWORD()
        if not self._ensure_kernel32().DeviceIoControl(
            self.handle, self.IOCTL_INPUT_COMMAND, input_buffer, len(request),
            output_buffer, output_size, ctypes.byref(returned), None,
        ):
            error = ctypes.get_last_error()
            raise BackendError(
                f"DeviceIoControl failed for {self.device_path}: {ctypes.FormatError(error)} ({error})"
            )
        return output_buffer.raw[:returned.value]


class Ps2FilterTransportPair:
    """Keep both original PS/2 owners through partial open/release/close."""

    KEYBOARD_DEVICE_PATH = r"\\.\ScrephPs2Keyboard"
    MOUSE_DEVICE_PATH = r"\\.\ScrephPs2Mouse"
    _MOUSE_COMMANDS = frozenset({DriverCommand.MOVE_RELATIVE,
                                DriverCommand.MOUSE_BUTTON, DriverCommand.MOUSE_WHEEL})

    def __init__(self, keyboard_transport: Any | None = None,
                 mouse_transport: Any | None = None) -> None:
        self.keyboard = keyboard_transport or DriverTransport(self.KEYBOARD_DEVICE_PATH)
        self.mouse = mouse_transport or DriverTransport(self.MOUSE_DEVICE_PATH)
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._opening = False
        self._writing = False
        self._closing_native = False
        self._closing = False
        self._closed_proven = False
        self._released: set[str] = set()
        self._closed: set[str] = set()
        self._close_generation = 0

    @property
    def is_open(self) -> bool:
        return not self._closing and self.keyboard.is_open and self.mouse.is_open

    @property
    def cleanup_complete(self) -> bool:
        return self._closed_proven and not self._opening and not self._writing and not self._closing_native

    def open(self) -> None:
        with self._state_lock:
            generation = self._close_generation
            if self._closing and not self._closed_proven:
                raise _owned_error(self, "PS/2 pair cleanup is pending")
        with self._lock:
            with self._state_lock:
                if generation != self._close_generation:
                    raise _owned_error(self, "PS/2 pair open was superseded by close")
                if self._closing and not self._closed_proven:
                    raise _owned_error(self, "PS/2 pair cleanup is pending")
                if self._opening or self._writing or self._closing_native:
                    raise _owned_error(self, "PS/2 pair native I/O is active")
                self._closing = self._closed_proven = False
                self._closed.clear()
                self._opening = True
            try:
                for transport in (self.keyboard, self.mouse):
                    with self._state_lock:
                        if self._closing:
                            raise _owned_error(self, "PS/2 pair close was requested during open")
                    transport.open()
                with self._state_lock:
                    if self._closing:
                        raise _owned_error(self, "PS/2 pair close was requested during open")
            except BaseException as error:
                # The failing transport may itself own a partially opened handle.
                with self._state_lock:
                    self._opening = False
                try:
                    self.close()
                except BaseException as cleanup_error:
                    error.cleanup_owner = self
                    error.cleanup_error = cleanup_error
                raise
            finally:
                with self._state_lock:
                    self._opening = False

    def close(self) -> None:
        with self._state_lock:
            self._closing = True
            self._close_generation += 1
        with self._lock:
            with self._state_lock:
                if self._opening or self._writing or self._closing_native:
                    raise _owned_error(self, "PS/2 pair cleanup is pending while I/O is active")
                self._closing_native = True
            failures = []
            try:
                for name, transport in (("keyboard", self.keyboard), ("mouse", self.mouse)):
                    if name in self._closed:
                        continue
                    try:
                        transport.close()
                    except Exception as error:
                        failures.append(f"{name}: {error}")
                    else:
                        self._closed.add(name)
            finally:
                with self._state_lock:
                    self._closing_native = False
            if failures:
                raise _owned_error(self, "Cannot close PS/2 filter transports: " + "; ".join(failures))
            with self._state_lock:
                self._closed_proven = True

    def probe(self) -> tuple[bool, str]:
        with self._lock:
            with self._state_lock:
                if self._closing and not self._closed_proven:
                    raise _owned_error(self, "PS/2 pair cleanup is pending")
            try:
                keyboard_ready, keyboard_detail = self.keyboard.probe()
                mouse_ready, mouse_detail = self.mouse.probe()
            except BaseException as error:
                with self._state_lock:
                    self._closing = True
                    self._closed_proven = False
                error.cleanup_owner = self
                raise
            return (keyboard_ready and mouse_ready,
                    f"keyboard=[{keyboard_detail}]; mouse=[{mouse_detail}]")

    def command(self, command: DriverCommand, *arguments: int) -> None:
        normalized = DriverCommand(command)
        with self._lock:
            with self._state_lock:
                if self._closing or self._opening or self._writing:
                    raise _owned_error(self, "PS/2 pair is closed or native I/O is active")
                self._writing = True
            try:
                if normalized in self._MOUSE_COMMANDS:
                    self._released.discard("mouse")
                    self.mouse.command(normalized, *arguments)
                elif normalized == DriverCommand.KEY_SCAN:
                    self._released.discard("keyboard")
                    self.keyboard.command(normalized, *arguments)
                elif normalized in {DriverCommand.PING, DriverCommand.RELEASE_ALL}:
                    failures = []
                    for name, transport in (("keyboard", self.keyboard), ("mouse", self.mouse)):
                        if normalized == DriverCommand.RELEASE_ALL and name in self._released:
                            continue
                        try:
                            transport.command(normalized, *arguments)
                        except Exception as error:
                            failures.append(f"{name}: {error}")
                        else:
                            if normalized == DriverCommand.RELEASE_ALL:
                                self._released.add(name)
                    if failures:
                        raise _owned_error(self, f"PS/2 filter {normalized.name} failed: " + "; ".join(failures))
                else:
                    raise BackendError(f"Unsupported PS/2 filter command: {normalized!r}")
            finally:
                with self._state_lock:
                    self._writing = False
