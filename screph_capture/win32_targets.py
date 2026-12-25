"""Win32 helpers for resolving foreground windows and physical monitors."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from ctypes import wintypes

from .contracts import (
    CaptureBackendUnavailableError,
    CaptureTargetUnavailableError,
    PhysicalRect,
)
from screph_process.messages import translate

MONITOR_DEFAULTTONEAREST = 0x00000002
GA_ROOT = 2
CCHDEVICENAME = 32
_USER32 = None


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * CCHDEVICENAME),
    ]


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """Relevant state for a top-level HWND capture target."""

    hwnd: int
    process_id: int
    title: str
    minimized: bool
    class_name: str = ""


@dataclass(frozen=True, slots=True)
class MonitorInfo:
    """Stable monitor identity and geometry reported by Win32."""

    handle: int
    device_name: str
    rect: PhysicalRect
    primary: bool


def _user32():
    global _USER32
    if os.name != "nt":
        raise CaptureTargetUnavailableError(
            "Win32 capture targets are available only on Windows"
        )
    if _USER32 is None:
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.RECT),
        ]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.GetClientRect.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.RECT),
        ]
        user32.GetClientRect.restype = wintypes.BOOL
        user32.ClientToScreen.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.POINT),
        ]
        user32.ClientToScreen.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_MonitorInfoEx),
        ]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        _USER32 = user32
    return _USER32


def is_window(hwnd: int | None) -> bool:
    if not hwnd:
        return False
    return bool(_user32().IsWindow(wintypes.HWND(hwnd)))


def get_window_info(hwnd: int) -> WindowInfo:
    user32 = _user32()
    if not user32.IsWindow(wintypes.HWND(hwnd)):
        raise CaptureTargetUnavailableError(translate(
            "CaptureMessages",
            "Окно HWND={hwnd} больше не существует",
        ).format(hwnd=hwnd))

    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(
        wintypes.HWND(hwnd),
        ctypes.byref(process_id),
    )
    title_length = int(user32.GetWindowTextLengthW(wintypes.HWND(hwnd)))
    title_buffer = ctypes.create_unicode_buffer(max(1, title_length + 1))
    user32.GetWindowTextW(
        wintypes.HWND(hwnd),
        title_buffer,
        len(title_buffer),
    )
    class_buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(
        wintypes.HWND(hwnd),
        class_buffer,
        len(class_buffer),
    )
    return WindowInfo(
        hwnd=int(hwnd),
        process_id=int(process_id.value),
        title=title_buffer.value,
        minimized=bool(user32.IsIconic(wintypes.HWND(hwnd))),
        class_name=class_buffer.value,
    )


def get_window_rect(hwnd: int) -> PhysicalRect:
    """Return the current top-level window bounds in physical screen pixels."""

    user32 = _user32()
    if not user32.IsWindow(wintypes.HWND(hwnd)):
        raise CaptureTargetUnavailableError(translate(
            "CaptureMessages",
            "Окно HWND={hwnd} больше не существует",
        ).format(hwnd=hwnd))
    rect = wintypes.RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        error_code = ctypes.get_last_error()
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "GetWindowRect(HWND={hwnd}) завершился с ошибкой {error_code}",
            ).format(hwnd=hwnd, error_code=error_code)
        )
    return PhysicalRect(
        left=int(rect.left),
        top=int(rect.top),
        width=int(rect.right - rect.left),
        height=int(rect.bottom - rect.top),
    )


def get_window_client_rect(hwnd: int) -> PhysicalRect | None:
    """Return client bounds in desktop pixels, or None if the window is unavailable."""
    user32 = _user32()
    handle = wintypes.HWND(hwnd)
    rect = wintypes.RECT()
    origin = wintypes.POINT(0, 0)
    if not user32.GetClientRect(handle, ctypes.byref(rect)):
        return None
    if not user32.ClientToScreen(handle, ctypes.byref(origin)):
        return None
    return PhysicalRect(
        left=int(origin.x),
        top=int(origin.y),
        width=int(rect.right - rect.left),
        height=int(rect.bottom - rect.top),
    )


def get_window_capture_rect(hwnd: int) -> PhysicalRect:
    """Physical visible-frame bounds used by Windows Graphics Capture.

    GetWindowRect includes invisible resize borders and can be DPI virtualized.
    DWMWA_EXTENDED_FRAME_BOUNDS describes the actual DWM surface, in physical
    desktop pixels. Never substitute raw window bounds when DWM cannot resolve
    the captured surface: doing so would fabricate its coordinate origin.
    """
    if not is_window(hwnd):
        raise CaptureTargetUnavailableError(translate(
            "CaptureMessages",
            "Окно HWND={hwnd} больше не существует",
        ).format(hwnd=hwnd))
    function = ctypes.windll.dwmapi.DwmGetWindowAttribute
    function.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    function.restype = ctypes.c_long  # HRESULT is a signed 32-bit LONG on Windows.
    rect = wintypes.RECT()
    result = function(wintypes.HWND(hwnd), wintypes.DWORD(9), ctypes.byref(rect), wintypes.DWORD(ctypes.sizeof(rect)))
    if result < 0:
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "DwmGetWindowAttribute(HWND={hwnd}, EXTENDED_FRAME_BOUNDS) завершился с "
                "HRESULT={result:#x}",
            ).format(hwnd=hwnd, result=result)
        )
    try:
        return PhysicalRect(int(rect.left), int(rect.top), int(rect.right-rect.left), int(rect.bottom-rect.top))
    except ValueError as exc:
        raise CaptureTargetUnavailableError(translate(
            "CaptureMessages",
            "DWM сообщает пустые границы HWND={hwnd}",
        ).format(hwnd=hwnd)) from exc


def get_foreground_window_info(
    *,
    exclude_process_id: int | None = None,
) -> WindowInfo | None:
    """Return the foreground top-level window unless it belongs to Screph."""

    hwnd = int(_user32().GetForegroundWindow() or 0)
    if not hwnd:
        return None
    info = get_window_info(hwnd)
    if exclude_process_id is not None and info.process_id == exclude_process_id:
        return None
    return info


def get_monitor_rect_for_window(hwnd: int) -> PhysicalRect:
    """Resolve the nearest monitor rectangle in physical desktop pixels."""

    return get_monitor_for_window(hwnd).rect


def get_monitor_for_window(hwnd: int) -> MonitorInfo:
    """Resolve the nearest monitor identity and physical geometry for a window."""

    user32 = _user32()
    monitor = user32.MonitorFromWindow(
        wintypes.HWND(hwnd),
        MONITOR_DEFAULTTONEAREST,
    )
    if not monitor:
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "Не удалось определить монитор для HWND={hwnd}",
            ).format(hwnd=hwnd)
        )

    return _get_monitor_info(int(monitor))


def enumerate_top_level_windows(
    *,
    exclude_process_id: int | None = None,
    z_order: bool = False,
) -> list[WindowInfo]:
    """Enumerate visible titled root windows in deterministic title order.

    ``z_order`` keeps the order of EnumWindows instead: topmost window first.
    """

    user32 = _user32()
    windows: list[WindowInfo] = []
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HWND,
        wintypes.LPARAM,
    )

    @callback_type
    def callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            if user32.GetAncestor(hwnd, GA_ROOT) != hwnd:
                return True
            info = get_window_info(int(hwnd))
            if not info.title.strip():
                return True
            if exclude_process_id is not None and info.process_id == exclude_process_id:
                return True
            windows.append(info)
        except CaptureTargetUnavailableError:
            return True
        return True

    if not user32.EnumWindows(callback, 0):
        error_code = ctypes.get_last_error()
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "EnumWindows завершился с ошибкой {error_code}",
            ).format(error_code=error_code)
        )
    if not z_order:
        windows.sort(key=lambda item: (item.title.casefold(), item.process_id, item.hwnd))
    return windows


def is_window_cloaked(hwnd: int) -> bool:
    """Whether DWM hides the window although it reports itself visible."""
    function = ctypes.windll.dwmapi.DwmGetWindowAttribute
    function.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    function.restype = ctypes.c_long
    cloaked = wintypes.DWORD()
    result = function(wintypes.HWND(hwnd), wintypes.DWORD(14), ctypes.byref(cloaked),
                      wintypes.DWORD(ctypes.sizeof(cloaked)))
    return result >= 0 and bool(cloaked.value)


def enumerate_monitors(*, native_order: bool = False) -> list[MonitorInfo]:
    """Enumerate physical monitors, optionally preserving native capture indexes.

    windows-capture's Monitor::from_index uses the one-based, unsorted
    EnumDisplayMonitors order. The normal UI order remains primary-first.
    """

    user32 = _user32()
    monitors: list[MonitorInfo] = []
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HANDLE,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    @callback_type
    def callback(monitor, _hdc, _rect, _lparam):
        monitors.append(_get_monitor_info(int(monitor)))
        return True

    if not user32.EnumDisplayMonitors(None, None, callback, 0):
        error_code = ctypes.get_last_error()
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "EnumDisplayMonitors завершился с ошибкой {error_code}",
            ).format(error_code=error_code)
        )
    if native_order:
        return monitors
    monitors.sort(
        key=lambda item: (
            not item.primary,
            item.rect.left,
            item.rect.top,
            item.device_name.casefold(),
        )
    )
    return monitors


def get_monitor_by_device_name(device_name: str) -> MonitorInfo:
    """Resolve a persisted monitor identity without substituting another display."""

    normalized = str(device_name or "").strip().casefold()
    if not normalized:
        raise CaptureTargetUnavailableError(translate(
            "CaptureMessages",
            "Монитор для захвата не выбран",
        ))
    normalized_alias = _normalize_display_device_name(device_name)
    for monitor in enumerate_monitors():
        if (
            monitor.device_name.casefold() == normalized
            or _normalize_display_device_name(monitor.device_name) == normalized_alias
        ):
            return monitor
    raise CaptureTargetUnavailableError(
        translate(
            "CaptureMessages",
            "Монитор {device_name!r} не подключен или больше недоступен",
        ).format(device_name=device_name)
    )


def _normalize_display_device_name(value: object) -> str:
    text = str(value or "").strip().casefold()
    if text.startswith("\\\\.\\"):
        return text[4:]
    return text


def _get_monitor_info(monitor_handle: int) -> MonitorInfo:
    user32 = _user32()
    monitor_info = _MonitorInfoEx()
    monitor_info.cbSize = ctypes.sizeof(_MonitorInfoEx)
    if not user32.GetMonitorInfoW(
        wintypes.HANDLE(monitor_handle),
        ctypes.byref(monitor_info),
    ):
        error_code = ctypes.get_last_error()
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "GetMonitorInfoW завершился с ошибкой {error_code}",
            ).format(error_code=error_code)
        )

    device_name = str(monitor_info.szDevice)
    return MonitorInfo(
        handle=int(monitor_handle),
        device_name=device_name,
        rect=_get_physical_display_rect(device_name),
        primary=bool(monitor_info.dwFlags & 1),
    )


def _get_physical_display_rect(device_name: str) -> PhysicalRect:
    try:
        import win32api
        import win32con
    except ImportError as exc:
        raise CaptureBackendUnavailableError(
            translate("CaptureMessages", "Для физических координат мониторов требуется pywin32.")
        ) from exc
    try:
        settings = win32api.EnumDisplaySettings(
            device_name,
            win32con.ENUM_CURRENT_SETTINGS,
        )
    except Exception as exc:
        raise CaptureTargetUnavailableError(
            translate(
                "CaptureMessages",
                "Не удалось получить физическую геометрию {device_name}: {exc}",
            ).format(device_name=device_name, exc=exc)
        ) from exc
    return PhysicalRect(
        left=int(settings.Position_x),
        top=int(settings.Position_y),
        width=int(settings.PelsWidth),
        height=int(settings.PelsHeight),
    )
