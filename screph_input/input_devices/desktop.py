"""Read-only desktop coordinates, windows and held controls selected by OS, without Qt."""

import ctypes
from ctypes import wintypes
import sys
from time import sleep

from .errors import InputEmulationError
from .protocol import CURSOR_STABLE_SECONDS
from .windows_coordinates import physical_coordinates


def _linux():
    """X11 owner of these observations on Linux, None on other systems."""
    if not sys.platform.startswith("linux"):
        return None
    from . import linux_desktop
    return linux_desktop


def monitor_identity(identifier: str) -> str:
    return identifier.casefold() if sys.platform == "win32" else identifier


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]


def foreground_identity():
    """Read-only identity used to defer resume while another app is active."""
    if linux := _linux():
        return linux.foreground_identity()
    if sys.platform != "win32":
        return None  # This platform has no qualified automatic-resume observer.
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.restype = wintypes.HWND
    return window_identity(user.GetForegroundWindow())


def window_identity(window):
    """The exact window, its process and owning thread (Linux: process start) or None if it vanished."""
    if linux := _linux():
        return linux.window_identity(window)
    if not window or sys.platform != "win32":
        return None
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    process = wintypes.DWORD()
    thread = user.GetWindowThreadProcessId(window, ctypes.byref(process)) if window else 0
    return (int(window), process.value, thread) if window and thread else None


def idle_seconds() -> float:
    """Seconds since the last OS keyboard/mouse input."""
    if linux := _linux():
        return linux.idle_seconds()
    if sys.platform != "win32":
        return 0.0
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32")
    user.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInputInfo)]
    user.GetLastInputInfo.restype = wintypes.BOOL
    kernel.GetTickCount.restype = wintypes.DWORD
    info = _LastInputInfo(ctypes.sizeof(_LastInputInfo), 0)
    if not user.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((kernel.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000.0


def input_activity():
    """Poll only during pause; tick is opaque (Windows does not promise ordering)."""
    if linux := _linux():
        return linux.input_activity()
    if sys.platform != "win32":
        raise InputEmulationError("Operator pause requires Windows or Linux X11 input observation")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInputInfo)]
    user.GetLastInputInfo.restype = wintypes.BOOL
    user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user.GetAsyncKeyState.restype = ctypes.c_short
    info = _LastInputInfo(ctypes.sizeof(_LastInputInfo), 0)
    if not user.GetLastInputInfo(ctypes.byref(info)):
        raise InputEmulationError("Cannot observe Windows input idle state")
    # Use only the current high bit, never the unreliable recently-pressed bit.
    held = any(user.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 5, 6, 16, 17, 18))
    return info.tick, held


def input_busy() -> bool:
    """Sample current use before acquiring control. No countdown from the last input."""
    activity, held = input_activity()
    if held or focus_controls_held():
        return True
    position = cursor_position()
    sleep(CURSOR_STABLE_SECONDS)
    return (cursor_position() != position or focus_controls_held()
            or input_activity() != (activity, False))


def focus_controls_held():
    """Observe held physical buttons and keys before moving for a focus request."""
    if linux := _linux():
        return linux.focus_controls_held()
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user.GetAsyncKeyState.restype = ctypes.c_short
    return any(user.GetAsyncKeyState(key) & 0x8000 for key in range(1, 255))


def mouse_button_held(button: str) -> bool:
    """Read the current physical button state on the active desktop."""
    if linux := _linux():
        return linux.mouse_button_held(button)
    vk = {"left": 0x01, "right": 0x02, "middle": 0x04, "x1": 0x05, "x2": 0x06}[button]
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user.GetAsyncKeyState.restype = ctypes.c_short
    return bool(user.GetAsyncKeyState(vk) & 0x8000)


def cursor_position() -> tuple[int, int]:
    if linux := _linux():
        return linux.cursor_position()
    if sys.platform != "win32":
        raise InputEmulationError("Local input coordinates require Windows")
    from .windows_coordinates import _coordinate_api
    user32 = _coordinate_api()
    with physical_coordinates():
        point = wintypes.POINT()
        if not user32.GetPhysicalCursorPos(ctypes.byref(point)):
            raise InputEmulationError(f"Cannot read physical cursor position: {ctypes.get_last_error()}")
        return int(point.x), int(point.y)


def list_monitors() -> list[dict]:
    if linux := _linux():
        return linux.list_monitors()
    if sys.platform != "win32":
        raise InputEmulationError("Local input monitors require Windows")
    import win32api
    import win32con

    monitors = []
    for handle, _dc, _rect in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        name = info["Device"]
        mode = win32api.EnumDisplaySettings(name, win32con.ENUM_CURRENT_SETTINGS)
        x, y, width, height = mode.Position_x, mode.Position_y, mode.PelsWidth, mode.PelsHeight
        monitors.append({"id": name, "handle": name, "name": name,
                         "rect": (x, y, x + width, y + height),
                         "width": width, "height": height,
                         "is_primary": bool(info["Flags"] & 1)})
    if not monitors or len({item["id"].casefold() for item in monitors}) != len(monitors):
        raise InputEmulationError("Windows did not report an unambiguous monitor layout")
    return sorted(monitors, key=lambda item: (*item["rect"][:2], item["id"].casefold()))


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    rects = [item["rect"] for item in list_monitors()]
    return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects) - 1, max(r[3] for r in rects) - 1
