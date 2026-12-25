"""Passive Windows Raw Input observer; no hook, suppression or key synthesis."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
from uuid import uuid4

from .emergency import EscapePressDetector
from .pause import PauseChordDetector

_INPUTSINK = 0x100
_DEVNOTIFY = 0x2000
_KEYBOARD_FLAGS = _INPUTSINK | _DEVNOTIFY


class _Device(ctypes.Structure):
    _fields_ = [("usagePage", wintypes.USHORT), ("usage", wintypes.USHORT),
                ("flags", wintypes.DWORD), ("hwnd", wintypes.HWND)]


def _registrations(user, usage):
    """Finite process registration read; never replace another HWND owner."""
    user.GetRegisteredRawInputDevices.argtypes = [ctypes.POINTER(_Device), ctypes.POINTER(wintypes.UINT), wintypes.UINT]
    user.GetRegisteredRawInputDevices.restype = wintypes.UINT
    count = wintypes.UINT()
    result = user.GetRegisteredRawInputDevices(None, ctypes.byref(count), ctypes.sizeof(_Device))
    if result == 0xFFFFFFFF and ctypes.get_last_error() != 122:
        raise ctypes.WinError(ctypes.get_last_error())
    if count.value > 64:
        raise RuntimeError("Raw Input registration inventory exceeds safety bound")
    if not count.value:
        return ()
    rows = (_Device * count.value)()
    result = user.GetRegisteredRawInputDevices(rows, ctypes.byref(count), ctypes.sizeof(_Device))
    if result == 0xFFFFFFFF or result > len(rows):
        raise RuntimeError("Raw Input registration inventory changed or is unavailable")
    return tuple((int(row.hwnd or 0), int(row.flags)) for row in rows[:result]
                 if row.usagePage == 1 and row.usage == usage)


def _keyboard_registrations(user):
    return _registrations(user, 6)


def _keyboard_registration_owned(user, hwnd):
    registrations = _keyboard_registrations(user)
    # Windows can omit DEVNOTIFY from readback. Keep requesting removal events,
    # but require the exact HWND, INPUTSINK and no other registration flags.
    return (hwnd > 0 and len(registrations) == 1 and
            registrations[0][0] == hwnd and
            registrations[0][1] & ~_DEVNOTIFY == _INPUTSINK)


class WindowsEscapeObserver:
    def __init__(self, panic, pause_toggle):
        self._detector = EscapePressDetector(panic)
        self._pause_detector = PauseChordDetector(pause_toggle)
        self._ready = threading.Event()
        self._thread = None
        self._hwnd = 0
        self._error = None

    def start(self):
        if sys.platform != "win32":
            raise RuntimeError("Global emergency keyboard observation is unsupported on this platform")
        self._thread = threading.Thread(target=self._run, name="input-emergency-raw-keyboard", daemon=True)
        self._thread.start()
        if not self._ready.wait(3):
            raise RuntimeError("Emergency Raw Input observer startup timed out")
        if self._error is not None:
            raise RuntimeError("Emergency Raw Input observer unavailable") from self._error

    def _run(self):
        import win32api
        import win32con
        import win32gui
        user = ctypes.WinDLL("user32", use_last_error=True)
        class Header(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("size", wintypes.DWORD),
                        ("device", wintypes.HANDLE), ("wparam", wintypes.WPARAM)]
        class Keyboard(ctypes.Structure):
            _fields_ = [("makeCode", wintypes.USHORT), ("flags", wintypes.USHORT),
                        ("reserved", wintypes.USHORT), ("key", wintypes.USHORT),
                        ("message", wintypes.UINT), ("extra", wintypes.ULONG)]
        user.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_Device), wintypes.UINT, wintypes.UINT]
        user.RegisterRawInputDevices.restype = wintypes.BOOL
        user.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
                                         ctypes.POINTER(wintypes.UINT), wintypes.UINT]
        user.GetRawInputData.restype = wintypes.UINT
        reserved = {0x1B: "escape", 0x11: "control", 0xA2: "control", 0xA3: "control",
                    0x12: "alt", 0xA4: "alt", 0xA5: "alt", 0x13: "pause", 0x03: "pause",
                    0x53: "s", 0x54: "t"}
        class_name = "ScrephInputEmergencyRaw-" + uuid4().hex
        registered = False
        try:
            def procedure(hwnd, message, wparam, lparam):
                if message == 0x401:
                    win32gui.PostQuitMessage(0)
                    return 0
                if message == 0xFE and wparam == 2:  # WM_INPUT_DEVICE_CHANGE / removal.
                    self._pause_detector.remove_device(int(lparam or 0))
                if message == 0xFF:  # WM_INPUT, received even without focus.
                    try:
                        size = wintypes.UINT()
                        header_size = ctypes.sizeof(Header)
                        result = user.GetRawInputData(lparam, 0x10000003, None, ctypes.byref(size), header_size)
                        if result != 0 or not header_size + ctypes.sizeof(Keyboard) <= size.value <= 1024:
                            raise RuntimeError("Emergency Raw Input header read failed")
                        buffer = ctypes.create_string_buffer(size.value)
                        result = user.GetRawInputData(lparam, 0x10000003, buffer, ctypes.byref(size), header_size)
                        if result != size.value or Header.from_buffer(buffer).type != 1:
                            raise RuntimeError("Emergency Raw Input keyboard read failed")
                        event = Keyboard.from_buffer(buffer, header_size)
                        key = reserved.get(event.key)
                        if key in {"control", "alt"}:
                            key += "_right" if event.flags & 2 else "_left"
                        if key is not None:
                            down = not bool(event.flags & 1)
                            self._detector.feed(key, down)
                            self._pause_detector.feed(key, down, device=int(Header.from_buffer(buffer).device or 0))
                    except BaseException as exc:
                        self._error = exc
                # DefWindowProc owns foreground WM_INPUT cleanup; no event is consumed.
                return win32gui.DefWindowProc(hwnd, message, wparam, lparam)
            instance = win32api.GetModuleHandle(None)
            cls = win32gui.WNDCLASS()
            cls.hInstance, cls.lpszClassName, cls.lpfnWndProc = instance, class_name, procedure
            win32gui.RegisterClass(cls)
            self._hwnd = win32gui.CreateWindowEx(0, class_name, "", win32con.WS_POPUP,
                0, 0, 0, 0, 0, 0, instance, None)
            # NOLEGACY is deliberately absent. Esc still reaches the application.
            if _keyboard_registrations(user):
                raise RuntimeError("Another process-local keyboard Raw Input owner is already registered")
            device = _Device(1, 6, _KEYBOARD_FLAGS, self._hwnd)  # RIDEV_INPUTSINK
            if not user.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(_Device)):
                raise ctypes.WinError(ctypes.get_last_error())
            registered = True
            self.assert_registration_owned()
            self._ready.set()
            win32gui.PumpMessages()
        except BaseException as exc:
            self._error = exc
            self._ready.set()
        finally:
            if registered:
                try:
                    if _keyboard_registration_owned(user, self._hwnd):
                        device = _Device(1, 6, 1, None)  # RIDEV_REMOVE needs NULL HWND.
                        user.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(_Device))
                except Exception:
                    pass  # Never remove a registration whose ownership is unknown.
            if self._hwnd and win32gui.IsWindow(self._hwnd):
                win32gui.DestroyWindow(self._hwnd)
            try:
                win32gui.UnregisterClass(class_name, win32api.GetModuleHandle(None))
            except Exception:
                pass

    @property
    def running(self):
        if self._thread is not None and self._thread.is_alive() and self._error is None:
            try:
                self.assert_registration_owned()
            except Exception as exc:
                self._error = exc
        return bool(self._thread is not None and self._thread.is_alive() and self._error is None)

    def assert_registration_owned(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        if self._error is not None or not _keyboard_registration_owned(user, self._hwnd):
            raise RuntimeError("Emergency Raw Input registration is unavailable or owned by another HWND")

    def close(self):
        import win32gui
        if self._hwnd and win32gui.IsWindow(self._hwnd):
            win32gui.PostMessage(self._hwnd, 0x401, 0, 0)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(2)
            if self._thread.is_alive():
                raise RuntimeError("Emergency Raw Input observer is still stopping")
