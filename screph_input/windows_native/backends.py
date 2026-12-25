"""Win32 and driver-transport backends for software input testing."""

from __future__ import annotations

import ctypes
import math
import platform
import sys
import threading
from ctypes import wintypes
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from .driver_transport import BackendError, DriverCommand, DriverTransport, Ps2FilterTransportPair

BACKEND_SEND_INPUT = "sendinput"
BACKEND_VHF = "vhf"
BACKEND_PS2_FILTER = "ps2_filter"
BACKEND_FAKER_INPUT = "faker_input"


@dataclass(frozen=True)
class BackendProbe:
    backend_id: str
    display_name: str
    available: bool
    connected: bool
    detail: str


@dataclass(frozen=True)
class KeyStroke:
    scan_code: int
    extended: bool
    modifier_vks: tuple[int, ...] = ()


class NativeInputBackend(Protocol):
    backend_id: str
    display_name: str

    def probe(self) -> BackendProbe: ...

    def initialize(self) -> bool: ...

    def cleanup(self) -> None: ...

    def move_to(self, x: int, y: int) -> bool: ...

    def get_cursor_position(self) -> tuple[int, int]: ...

    def mouse_press(self, button: str) -> bool: ...

    def mouse_release(self, button: str) -> bool: ...

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> bool: ...

    def validate_text(self, text: str) -> None: ...

    def key_press_with_delay(self, key: str, delay_ms: int = 100) -> bool: ...

    def stop_input(self) -> bool: ...


ULONG_PTR = (
    ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else wintypes.ULONG
)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = (
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    )


class _INPUTUNION(ctypes.Union):
    _fields_ = (("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT))


class _INPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = (("type", wintypes.DWORD), ("data", _INPUTUNION))


class Win32InputApi:
    """Small checked wrapper around the documented User32 input functions."""

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1

    MOUSEEVENTF_MOVE = 0x0001
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_MIDDLEDOWN = 0x0020
    MOUSEEVENTF_MIDDLEUP = 0x0040
    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_HWHEEL = 0x01000
    MOUSEEVENTF_VIRTUALDESK = 0x4000
    MOUSEEVENTF_ABSOLUTE = 0x8000

    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_SCANCODE = 0x0008
    MAPVK_VK_TO_VSC_EX = 4

    SM_XVIRTUALSCREEN = 76
    SM_YVIRTUALSCREEN = 77
    SM_CXVIRTUALSCREEN = 78
    SM_CYVIRTUALSCREEN = 79

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise BackendError("Windows native input is available only on Windows")
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self._configure_signatures()

    def _configure_signatures(self) -> None:
        self.user32.SendInput.argtypes = (
            wintypes.UINT,
            ctypes.POINTER(_INPUT),
            ctypes.c_int,
        )
        self.user32.SendInput.restype = wintypes.UINT
        self.user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        self.user32.GetCursorPos.restype = wintypes.BOOL
        self.user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        self.user32.VkKeyScanW.argtypes = (wintypes.WCHAR,)
        self.user32.VkKeyScanW.restype = ctypes.c_short
        self.user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
        self.user32.MapVirtualKeyW.restype = wintypes.UINT
        self.shell32.IsUserAnAdmin.argtypes = ()
        self.shell32.IsUserAnAdmin.restype = wintypes.BOOL

    @staticmethod
    def _last_error(operation: str) -> BackendError:
        error = ctypes.get_last_error()
        return BackendError(
            f"{operation} failed: {ctypes.FormatError(error)} ({error})"
        )

    def send_mouse(self, dx: int, dy: int, data: int, flags: int) -> None:
        event = _INPUT(
            type=self.INPUT_MOUSE,
            mi=_MOUSEINPUT(
                int(dx),
                int(dy),
                int(data) & 0xFFFFFFFF,
                int(flags),
                0,
                0,
            ),
        )
        self._send(event)

    def send_key(self, scan_code: int, *, key_up: bool, extended: bool) -> None:
        flags = self.KEYEVENTF_SCANCODE
        if key_up:
            flags |= self.KEYEVENTF_KEYUP
        if extended:
            flags |= self.KEYEVENTF_EXTENDEDKEY
        event = _INPUT(
            type=self.INPUT_KEYBOARD,
            ki=_KEYBDINPUT(0, int(scan_code), flags, 0, 0),
        )
        self._send(event)

    def _send(self, event: _INPUT) -> None:
        release_only = (event.type == self.INPUT_KEYBOARD and bool(event.ki.dwFlags & self.KEYEVENTF_KEYUP))
        if event.type == self.INPUT_MOUSE:
            releases = self.MOUSEEVENTF_LEFTUP | self.MOUSEEVENTF_RIGHTUP | self.MOUSEEVENTF_MIDDLEUP
            release_only = bool(event.mi.dwFlags & releases) and not (event.mi.dwFlags & ~releases)
        if not release_only:
            from screph_input.input_devices.emergency import check_input_dispatch
            check_input_dispatch()
        sent = self.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT))
        if sent != 1:
            raise self._last_error("SendInput")

    def cursor_position(self) -> tuple[int, int]:
        point = wintypes.POINT()
        if not self.user32.GetCursorPos(ctypes.byref(point)):
            raise self._last_error("GetCursorPos")
        return int(point.x), int(point.y)

    def virtual_screen(self) -> tuple[int, int, int, int]:
        return (
            int(self.user32.GetSystemMetrics(self.SM_XVIRTUALSCREEN)),
            int(self.user32.GetSystemMetrics(self.SM_YVIRTUALSCREEN)),
            int(self.user32.GetSystemMetrics(self.SM_CXVIRTUALSCREEN)),
            int(self.user32.GetSystemMetrics(self.SM_CYVIRTUALSCREEN)),
        )

    def vk_key_scan(self, character: str) -> int:
        return int(self.user32.VkKeyScanW(character))

    def scan_for_vk(self, virtual_key: int) -> tuple[int, bool]:
        raw = int(self.user32.MapVirtualKeyW(virtual_key, self.MAPVK_VK_TO_VSC_EX))
        if raw == 0:
            raise BackendError(
                f"Cannot map virtual key 0x{virtual_key:02X} to a scan code"
            )
        return raw & 0xFF, bool(raw & 0xFF00)

    def is_admin(self) -> bool:
        return bool(self.shell32.IsUserAnAdmin())


class KeyboardMapper:
    VK_SHIFT = 0x10
    VK_CONTROL = 0x11
    VK_MENU = 0x12
    SPECIAL_KEYS = {
        "\b": 0x08,
        "\t": 0x09,
        "\n": 0x0D,
        "\r": 0x0D,
        "escape": 0x1B,
        "space": 0x20,
        "left": 0x25,
        "up": 0x26,
        "right": 0x27,
        "down": 0x28,
        "delete": 0x2E,
    }

    def __init__(self, api: Any) -> None:
        self.api = api

    def stroke_for_key(self, key: str) -> KeyStroke:
        normalized = str(key)
        special_vk = self.SPECIAL_KEYS.get(normalized.lower())
        if special_vk is not None:
            scan, extended = self.api.scan_for_vk(special_vk)
            return KeyStroke(scan, extended)
        if len(normalized) != 1:
            raise BackendError(f"Unsupported keyboard key: {key!r}")

        mapped = int(self.api.vk_key_scan(normalized))
        if mapped == -1:
            raise BackendError(
                f"Character {normalized!r} is unavailable in the active keyboard layout"
            )
        virtual_key = mapped & 0xFF
        shift_state = (mapped >> 8) & 0xFF
        modifiers: list[int] = []
        if shift_state & 0x02:
            modifiers.append(self.VK_CONTROL)
        if shift_state & 0x04:
            modifiers.append(self.VK_MENU)
        if shift_state & 0x01:
            modifiers.append(self.VK_SHIFT)
        scan, extended = self.api.scan_for_vk(virtual_key)
        return KeyStroke(scan, extended, tuple(modifiers))

    def modifier_strokes(self, stroke: KeyStroke) -> tuple[KeyStroke, ...]:
        return tuple(
            KeyStroke(*self.api.scan_for_vk(virtual_key))
            for virtual_key in stroke.modifier_vks
        )


class Win32SendInputBackend:
    """Finite diagnostic input owner; Stop revokes a sequence before drain."""

    backend_id = BACKEND_SEND_INPUT
    display_name = "Win32 SendInput"

    _BUTTON_FLAGS = {
        "left": (
            Win32InputApi.MOUSEEVENTF_LEFTDOWN,
            Win32InputApi.MOUSEEVENTF_LEFTUP,
        ),
        "right": (
            Win32InputApi.MOUSEEVENTF_RIGHTDOWN,
            Win32InputApi.MOUSEEVENTF_RIGHTUP,
        ),
        "middle": (
            Win32InputApi.MOUSEEVENTF_MIDDLEDOWN,
            Win32InputApi.MOUSEEVENTF_MIDDLEUP,
        ),
    }

    def __init__(self, api: Any | None = None) -> None:
        self.api = api if api is not None else Win32InputApi()
        self.mapper = KeyboardMapper(self.api)
        self._held_buttons: set[str] = set()
        self._held_keys: set[tuple[int, bool]] = set()
        self._initialized = False
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._cancel = threading.Event()
        self._generation = 0
        self._closing = False
        self._stopping = False
        self._cleanup_complete = False
        self._native_active = False

    def _owned_error(self, message: str) -> BackendError:
        error = BackendError(message)
        error.cleanup_owner = self
        return error

    def _require_generation(self, generation: int) -> None:
        with self._state_lock:
            if self._closing or self._stopping or generation != self._generation:
                raise self._owned_error("SendInput sequence was stopped or cleanup is pending")

    @contextmanager
    def _native_io(self, generation: int | None = None, *,
                   held_key: tuple[int, bool] | None = None,
                   held_button: str | None = None):
        with self._state_lock:
            if generation is not None:
                self._require_generation(generation)
            if self._native_active:
                raise self._owned_error("SendInput native I/O is already active")
            self._native_active = True
            # A send may take effect before raising. Keep its possible held
            # state from admission until an independent release is confirmed.
            if held_key is not None:
                self._held_keys.add(held_key)
            if held_button is not None:
                self._held_buttons.add(held_button)
        try:
            yield
        finally:
            with self._state_lock:
                self._native_active = False

    def _initialize(self, generation: int) -> None:
        self._require_generation(generation)
        if not self._initialized:
            with self._native_io(generation):
                self.api.cursor_position()
            self._require_generation(generation)
            with self._state_lock:
                self._initialized = True

    @contextmanager
    def _operation(self):
        with self._state_lock:
            generation = self._generation
            self._require_generation(generation)
        with self._lock:
            self._require_generation(generation)
            try:
                self._initialize(generation)
                yield generation
            except BaseException as error:
                with self._state_lock:
                    self._stopping = True
                    self._cancel.set()
                error.cleanup_owner = self
                raise

    @property
    def cleanup_complete(self) -> bool:
        with self._state_lock:
            return (self._cleanup_complete and not self._native_active
                    and not self._held_keys and not self._held_buttons)

    def probe(self) -> BackendProbe:
        with self._state_lock:
            if (self._closing and not self._cleanup_complete) or self._stopping:
                raise self._owned_error("SendInput cleanup or stop is pending")
            return BackendProbe(
                self.backend_id, self.display_name, True, self._initialized,
                "User32.SendInput; low-level hooks mark these events as injected",
            )

    def initialize(self) -> bool:
        with self._state_lock:
            generation = self._generation
            if (self._closing and not self._cleanup_complete) or self._stopping or self._native_active:
                raise self._owned_error("SendInput cleanup, stop or native I/O is pending")
        with self._lock:
            with self._state_lock:
                if generation != self._generation:
                    raise self._owned_error("SendInput initialize was superseded by stop or cleanup")
                if self._closing:
                    self._closing = self._cleanup_complete = False
                    self._cancel.clear()
                    self._generation += 1
                generation = self._generation
            try:
                self._initialize(generation)
            except BaseException as error:
                with self._state_lock:
                    self._stopping = True
                    self._cancel.set()
                error.cleanup_owner = self
                raise
            return True

    def cleanup(self) -> None:
        with self._state_lock:
            self._closing = True
            self._generation += 1
            self._cancel.set()
        with self._lock:
            with self._state_lock:
                if self._native_active:
                    raise self._owned_error("SendInput cleanup is pending while native I/O is active")
            self._release_all()
            with self._state_lock:
                self._initialized = self._stopping = False
                self._cleanup_complete = True

    def get_cursor_position(self) -> tuple[int, int]:
        return self.api.cursor_position()

    def move_to(self, x: int, y: int) -> bool:
        with self._operation() as generation:
            with self._native_io(generation):
                left, top, width, height = self.api.virtual_screen()
            if width <= 0 or height <= 0:
                raise BackendError(f"Invalid Windows virtual screen: {(left, top, width, height)}")
            if not left <= int(x) < left + width or not top <= int(y) < top + height:
                raise BackendError(f"Target {(x, y)} is outside virtual screen {(left, top, width, height)}")
            normalized_x = round((int(x) - left) * 65535 / max(width - 1, 1))
            normalized_y = round((int(y) - top) * 65535 / max(height - 1, 1))
            with self._native_io(generation):
                self.api.send_mouse(
                    normalized_x, normalized_y, 0,
                    Win32InputApi.MOUSEEVENTF_MOVE | Win32InputApi.MOUSEEVENTF_ABSOLUTE
                    | Win32InputApi.MOUSEEVENTF_VIRTUALDESK,
                )
            self._require_generation(generation)
        return True

    def mouse_press(self, button: str) -> bool:
        normalized = str(button).lower()
        try:
            down_flag, _ = self._BUTTON_FLAGS[normalized]
        except KeyError as exc:
            raise BackendError(f"Unsupported mouse button: {button!r}") from exc
        with self._operation() as generation:
            with self._native_io(generation, held_button=normalized):
                self.api.send_mouse(0, 0, 0, down_flag)
            self._require_generation(generation)
        return True

    def mouse_release(self, button: str) -> bool:
        normalized = str(button).lower()
        try:
            _, up_flag = self._BUTTON_FLAGS[normalized]
        except KeyError as exc:
            raise BackendError(f"Unsupported mouse button: {button!r}") from exc
        with self._operation() as generation:
            with self._native_io(generation):
                self.api.send_mouse(0, 0, 0, up_flag)
                with self._state_lock:
                    self._held_buttons.discard(normalized)
            self._require_generation(generation)
        return True

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> bool:
        with self._operation() as generation:
            for amount, flag in ((vertical, Win32InputApi.MOUSEEVENTF_WHEEL),
                                 (horizontal, Win32InputApi.MOUSEEVENTF_HWHEEL)):
                if amount:
                    with self._native_io(generation):
                        self.api.send_mouse(0, 0, int(amount) * 120, flag)
                    self._require_generation(generation)
        return True

    def validate_text(self, text: str) -> None:
        for index, character in enumerate(text):
            try:
                self.mapper.stroke_for_key(character)
            except BackendError as exc:
                raise BackendError(
                    f"Unsupported text character at index {index}: {character!r}: {exc}"
                ) from exc

    def key_press_with_delay(self, key: str, delay_ms: int = 100) -> bool:
        stroke = self.mapper.stroke_for_key(key)
        modifiers = self.mapper.modifier_strokes(stroke)
        with self._operation() as generation:
            try:
                for modifier in modifiers:
                    self._key_event(generation, modifier, key_up=False)
                self._key_event(generation, stroke, key_up=False)
                self._cancel.wait(max(0, int(delay_ms)) / 1000)
                self._require_generation(generation)
                for pressed_stroke in reversed((*modifiers, stroke)):
                    self._key_event(generation, pressed_stroke, key_up=True)
            except BaseException as error:
                with self._state_lock:
                    can_release = generation == self._generation and not self._closing
                if can_release:
                    try:
                        self._release_all()
                    except BaseException as cleanup_error:
                        error.cleanup_error = cleanup_error
                error.cleanup_owner = self
                raise
        return True

    def _key_event(self, generation: int, stroke: KeyStroke, *, key_up: bool) -> None:
        identity = (stroke.scan_code, stroke.extended)
        with self._native_io(generation, held_key=None if key_up else identity):
            self.api.send_key(stroke.scan_code, key_up=key_up, extended=stroke.extended)
            if key_up:
                with self._state_lock:
                    self._held_keys.discard(identity)
        self._require_generation(generation)

    def _release_all(self) -> None:
        failures: list[str] = []
        for scan_code, extended in tuple(self._held_keys):
            try:
                with self._native_io():
                    self.api.send_key(scan_code, key_up=True, extended=extended)
                    with self._state_lock:
                        self._held_keys.discard((scan_code, extended))
            except Exception as exc:
                failures.append(f"scan {scan_code}: {exc}")
        for button in tuple(self._held_buttons):
            try:
                with self._native_io():
                    self.api.send_mouse(0, 0, 0, self._BUTTON_FLAGS[button][1])
                    with self._state_lock:
                        self._held_buttons.discard(button)
            except Exception as exc:
                failures.append(f"button {button}: {exc}")
        if failures:
            raise self._owned_error("Cannot release native input: " + "; ".join(failures))

    def stop_input(self) -> bool:
        with self._state_lock:
            self._generation += 1
            generation = self._generation
            self._stopping = True
            self._cancel.set()
        with self._lock:
            with self._state_lock:
                if self._native_active:
                    raise self._owned_error("SendInput stop is pending while native I/O is active")
                if self._closing:
                    if self._cleanup_complete:
                        self._stopping = False
                        return True
                    raise self._owned_error("SendInput cleanup is pending")
            self._release_all()
            with self._state_lock:
                if generation == self._generation and not self._closing:
                    self._stopping = False
                    self._cancel.clear()
        return True


class DriverInputBackend:
    _BUTTON_CODES = {"left": 1, "right": 2, "middle": 3}

    def __init__(
        self,
        backend_id: str,
        display_name: str,
        device_path: str,
        *,
        transport: Any | None = None,
        api: Any | None = None,
    ) -> None:
        self.backend_id = backend_id
        self.display_name = display_name
        self.device_path = device_path
        self.transport = transport or DriverTransport(device_path)
        self.api = api if api is not None else Win32InputApi()
        self.mapper = KeyboardMapper(self.api)
        self._connected = False
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._cancel = threading.Event()
        self._generation = 0
        self._closing = False
        self._stopping = False
        self._cleanup_complete = False
        self._transport_started = False
        self._native_active = False
        self._release_required = False

    def _owned_error(self, message: str) -> BackendError:
        error = BackendError(message)
        error.cleanup_owner = self
        return error

    def _require_generation(self, generation: int) -> None:
        with self._state_lock:
            if self._closing or self._stopping or generation != self._generation:
                raise self._owned_error("Driver input sequence was stopped or cleanup is pending")

    @contextmanager
    def _native_io(self, generation: int | None = None, *,
                   release_required: bool = False, transport_started: bool = False):
        with self._state_lock:
            if generation is not None:
                self._require_generation(generation)
            if self._native_active:
                raise self._owned_error("Driver native I/O is already active")
            self._native_active = True
            if release_required:
                # Record possible effects only when their I/O is admitted.
                self._release_required = True
            if transport_started:
                self._transport_started = True
        try:
            yield
        finally:
            with self._state_lock:
                self._native_active = False

    def _connect(self, generation: int) -> None:
        self._require_generation(generation)
        if self._connected:
            return
        with self._native_io(generation, transport_started=True):
            self.transport.open()
        self._require_generation(generation)
        with self._native_io(generation):
            self.transport.command(DriverCommand.PING)
        self._require_generation(generation)
        with self._state_lock:
            self._connected = True

    @contextmanager
    def _operation(self):
        with self._state_lock:
            generation = self._generation
            self._require_generation(generation)
        with self._lock:
            self._require_generation(generation)
            try:
                # First use may connect, but cleanup requires explicit initialize.
                self._connect(generation)
                yield generation
            except BaseException as error:
                with self._state_lock:
                    self._stopping = True
                    self._cancel.set()
                error.cleanup_owner = self
                raise

    def _command(self, generation: int, command: DriverCommand, *arguments: int) -> None:
        with self._native_io(generation, release_required=True):
            self.transport.command(command, *arguments)
        self._require_generation(generation)

    @property
    def cleanup_complete(self) -> bool:
        with self._state_lock:
            return self._cleanup_complete and not self._native_active

    def probe(self) -> BackendProbe:
        with self._operation_probe():
            available, detail = self.transport.probe()
            return BackendProbe(self.backend_id, self.display_name, available,
                                self._connected, detail)

    @contextmanager
    def _operation_probe(self):
        with self._lock:
            with self._state_lock:
                if self._native_active or (self._closing and not self._cleanup_complete) or self._stopping:
                    raise self._owned_error("Driver cleanup is pending")
            try:
                with self._native_io():
                    yield
            except BaseException as error:
                # Temporary probe handles still belong to this backend when
                # their close fails; a later cleanup must not become a no-op.
                with self._state_lock:
                    self._closing = self._transport_started = True
                    self._cleanup_complete = False
                    self._generation += 1
                    self._cancel.set()
                error.cleanup_owner = self
                raise

    def initialize(self) -> bool:
        with self._state_lock:
            generation = self._generation
            if (self._closing and not self._cleanup_complete) or self._stopping or self._native_active:
                raise self._owned_error("Driver cleanup, stop or native I/O is pending")
        with self._lock:
            with self._state_lock:
                if generation != self._generation:
                    raise self._owned_error("Driver initialize was superseded by stop or cleanup")
                if self._closing:
                    if not self._cleanup_complete:
                        raise self._owned_error("Driver cleanup is pending")
                    self._closing = self._cleanup_complete = False
                    self._stopping = False
                    self._cancel.clear()
                    self._generation += 1
                if self._stopping or self._native_active:
                    raise self._owned_error("Driver stop or native I/O is pending")
                generation = self._generation
            try:
                self._connect(generation)
            except BaseException as error:
                with self._state_lock:
                    self._stopping = True
                    self._cancel.set()
                error.cleanup_owner = self
                raise
            return True

    def cleanup(self) -> None:
        with self._state_lock:
            self._closing = True
            self._generation += 1
            self._cancel.set()
        with self._lock:
            with self._state_lock:
                if self._native_active:
                    raise self._owned_error("Driver cleanup is pending while native I/O is active")
            try:
                self._release_all()
                if self._transport_started:
                    with self._native_io():
                        self.transport.close()
            except BaseException as error:
                error.cleanup_owner = self
                raise
            with self._state_lock:
                self._connected = self._transport_started = False
                self._cleanup_complete = True
                self._stopping = False

    def _release_all(self) -> None:
        if self._release_required:
            with self._native_io():
                self.transport.command(DriverCommand.RELEASE_ALL)
            with self._state_lock:
                self._release_required = False

    def get_cursor_position(self) -> tuple[int, int]:
        return self.api.cursor_position()

    def move_to(self, x: int, y: int) -> bool:
        with self._operation() as generation:
            current_x, current_y = self.get_cursor_position()
            delta_x, delta_y = int(x) - current_x, int(y) - current_y
            steps = max(1, math.ceil(max(abs(delta_x), abs(delta_y)) / 127))
            previous_x = previous_y = 0
            for index in range(1, steps + 1):
                progress_x = round(delta_x * index / steps)
                progress_y = round(delta_y * index / steps)
                self._command(generation, DriverCommand.MOVE_RELATIVE,
                              progress_x - previous_x, progress_y - previous_y)
                previous_x, previous_y = progress_x, progress_y
        return True

    def mouse_press(self, button: str) -> bool:
        return self._mouse_button(button, True)

    def mouse_release(self, button: str) -> bool:
        return self._mouse_button(button, False)

    def _mouse_button(self, button: str, pressed: bool) -> bool:
        normalized = str(button).lower()
        try:
            code = self._BUTTON_CODES[normalized]
        except KeyError as exc:
            raise BackendError(f"Unsupported mouse button: {button!r}") from exc
        with self._operation() as generation:
            self._command(generation, DriverCommand.MOUSE_BUTTON, code, int(pressed))
        return True

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> bool:
        with self._operation() as generation:
            vertical, horizontal = int(vertical), int(horizontal)
            while vertical or horizontal:
                v = max(-127, min(127, vertical))
                h = max(-127, min(127, horizontal))
                self._command(generation, DriverCommand.MOUSE_WHEEL, v, h)
                vertical, horizontal = vertical - v, horizontal - h
        return True

    def validate_text(self, text: str) -> None:
        for index, character in enumerate(text):
            try:
                self.mapper.stroke_for_key(character)
            except BackendError as exc:
                raise BackendError(
                    f"Unsupported text character at index {index}: {character!r}: {exc}"
                ) from exc

    def key_press_with_delay(self, key: str, delay_ms: int = 100) -> bool:
        stroke = self.mapper.stroke_for_key(key)
        modifiers = self.mapper.modifier_strokes(stroke)
        with self._operation() as generation:
            try:
                for modifier in modifiers:
                    self._key_event(generation, modifier, True)
                self._key_event(generation, stroke, True)
                self._cancel.wait(max(0, int(delay_ms)) / 1000)
                self._require_generation(generation)
                for pressed_stroke in reversed((*modifiers, stroke)):
                    self._key_event(generation, pressed_stroke, False)
            except BaseException as error:
                # A failed modifier/key dispatch can already have taken effect.
                # The serial lock retains this exact connection. A revoked
                # generation leaves release to its Stop/cleanup owner instead.
                with self._state_lock:
                    can_release = generation == self._generation and not self._closing
                if can_release:
                    try:
                        self._release_all()
                    except BaseException as cleanup_error:
                        error.cleanup_error = cleanup_error
                error.cleanup_owner = self
                raise
        return True

    def _key_event(self, generation: int, stroke: KeyStroke, pressed: bool) -> None:
        self._command(
            generation,
            DriverCommand.KEY_SCAN,
            stroke.scan_code,
            int(stroke.extended),
            int(pressed),
        )

    def stop_input(self) -> bool:
        with self._state_lock:
            self._generation += 1
            generation = self._generation
            self._stopping = True
            self._cancel.set()
        with self._lock:
            with self._state_lock:
                if self._native_active:
                    raise self._owned_error("Driver stop is pending while native I/O is active")
                if self._closing:
                    if self._cleanup_complete:
                        self._stopping = False
                        return True
                    raise self._owned_error("Driver cleanup is pending")
            try:
                self._release_all()
            except BaseException as error:
                error.cleanup_owner = self
                raise
            with self._state_lock:
                if generation == self._generation and not self._closing:
                    self._stopping = False
                    self._cancel.clear()
        return True


def create_windows_input_backends(
    *, api: Any | None = None
) -> dict[str, NativeInputBackend]:
    from .faker_input import FakerInputBackend

    shared_api = api if api is not None else Win32InputApi()
    return {
        BACKEND_SEND_INPUT: Win32SendInputBackend(shared_api),
        BACKEND_FAKER_INPUT: FakerInputBackend(api=shared_api),
        BACKEND_VHF: DriverInputBackend(
            BACKEND_VHF,
            "Virtual HID Framework",
            r"\\.\ScrephVhfInput",
            api=shared_api,
        ),
        BACKEND_PS2_FILTER: DriverInputBackend(
            BACKEND_PS2_FILTER,
            "PS/2 filter (i8042prt)",
            "Screph PS/2 keyboard + mouse filters",
            transport=Ps2FilterTransportPair(),
            api=shared_api,
        ),
    }


def probe_i8042_environment() -> dict[str, Any]:
    result: dict[str, Any] = {
        "platform": platform.platform(),
        "windows": sys.platform == "win32",
        "i8042_service": False,
        "ps2_pnp_ids": [],
        "ps2_devices": [],
    }
    if sys.platform != "win32":
        return result

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Services\i8042prt",
        ):
            result["i8042_service"] = True
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Enum\ACPI",
        ) as acpi:
            index = 0
            while True:
                try:
                    identifier = winreg.EnumKey(acpi, index)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(acpi, identifier) as hardware_key:
                        instance_index = 0
                        while True:
                            try:
                                instance = winreg.EnumKey(
                                    hardware_key,
                                    instance_index,
                                )
                            except OSError:
                                break
                            instance_index += 1
                            try:
                                with winreg.OpenKey(hardware_key, instance) as device_key:
                                    service = str(
                                        winreg.QueryValueEx(device_key, "Service")[0]
                                    )
                                    if service.lower() != "i8042prt":
                                        continue
                                    device: dict[str, str] = {
                                        "hardware_id": identifier,
                                        "instance_id": f"ACPI\\{identifier}\\{instance}",
                                        "service": service,
                                    }
                                    for value_name, field in (
                                        ("ClassGUID", "class_guid"),
                                        ("DeviceDesc", "description"),
                                        ("FriendlyName", "friendly_name"),
                                    ):
                                        try:
                                            device[field] = str(
                                                winreg.QueryValueEx(
                                                    device_key,
                                                    value_name,
                                                )[0]
                                            )
                                        except OSError:
                                            pass
                                    result["ps2_devices"].append(device)
                                    result["ps2_pnp_ids"].append(identifier)
                            except OSError:
                                continue
                except OSError:
                    pass
                index += 1
        result["ps2_pnp_ids"] = sorted(set(result["ps2_pnp_ids"]))
    except OSError as exc:
        result["registry_probe_error"] = str(exc)
    return result


__all__ = [
    "BACKEND_FAKER_INPUT",
    "BACKEND_PS2_FILTER",
    "BACKEND_SEND_INPUT",
    "BACKEND_VHF",
    "BackendError",
    "BackendProbe",
    "DriverInputBackend",
    "KeyboardMapper",
    "KeyStroke",
    "NativeInputBackend",
    "Win32InputApi",
    "Win32SendInputBackend",
    "create_windows_input_backends",
    "probe_i8042_environment",
]
