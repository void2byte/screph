"""Host platform policy for the first portable desktop source profile.

This describes implemented integration support, not runtime readiness or
permission grants. Owners must still validate their dependencies and inputs.
"""

from __future__ import annotations

import os
import sys
from typing import Literal
from screph_process.messages import translate


def current_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    return "unsupported"


def _has_wayland_session_marker() -> bool:
    return (
        os.environ.get("XDG_SESSION_TYPE", "").strip().lower() == "wayland"
        or bool(os.environ.get("WAYLAND_DISPLAY", "").strip())
    )


def is_linux_x11_session() -> bool:
    """XWayland is not permission to read/control the Wayland desktop."""
    return (
        current_platform() == "linux"
        and bool(os.environ.get("DISPLAY", "").strip())
        and not _has_wayland_session_marker()
    )


def supports_screen_capture() -> bool:
    return current_platform() == "windows" or is_linux_x11_session()


def supports_window_capture() -> bool:
    """Shared window-session integration; native readiness belongs to its provider."""
    return current_platform() == "windows" or is_linux_x11_session()


def supports_window_tracking() -> bool:
    return current_platform() == "windows" or is_linux_x11_session()


def supports_action_recording() -> bool:
    return current_platform() == "windows"


def supports_live_source_capture() -> bool:
    """Worker integration support; device/codecs and Linux kernel remain readiness gates."""
    return current_platform() in {"windows", "linux"}


def supports_global_hotkeys() -> bool:
    """The X11 observer requires an explicitly identified pure X11 session.

    Device topology, keyboard controls and keymap admission remain the native
    owner's readiness checks; DISPLAY alone never enables this observer.
    """
    return current_platform() == "windows" or (
        is_linux_x11_session()
        and os.environ.get("XDG_SESSION_TYPE", "").lower() == "x11"
        and not os.environ.get("WAYLAND_DISPLAY")
        and not os.environ.get("XWAYLAND_DISPLAY")
    )


def supports_native_input() -> bool:
    """Implementation applicability; device permissions belong to input readiness."""
    return current_platform() == "windows" or is_linux_x11_session()


def default_desktop_capture_backend() -> str:
    return {"windows": "windows-capture-desktop", "linux": "x11"}.get(current_platform(), "mss")


def screen_capture_unavailable_reason_code() -> Literal[
    "wayland", "missing_x11_display", "unsupported_platform"
] | None:
    """Qt-free reason identity; the Capture UI owns translated presentation."""
    if supports_screen_capture():
        return None
    if current_platform() == "linux":
        return "wayland" if _has_wayland_session_marker() else "missing_x11_display"
    return "unsupported_platform"


def screen_capture_unavailable_reason() -> str:
    reason = screen_capture_unavailable_reason_code()
    if reason is None:
        return ""
    if reason == "wayland":
        return translate(
            "ApplicationMessages",
            "Захват рабочего стола Wayland пока не реализован; требуется сеанс X11.",
        )
    if reason == "missing_x11_display":
        return translate(
            "ApplicationMessages",
            "Для захвата рабочего стола Linux требуется доступный X11 DISPLAY.",
        )
    return translate(
        "ApplicationMessages",
        "Захват рабочего стола не поддерживается на этой платформе",
    )


def capture_scope_supported(mode: str) -> bool:
    if not supports_screen_capture():
        return False
    if mode in {"selected_region", "selected_monitor"}:
        return True
    if mode == "active_monitor":
        return supports_window_tracking()
    if mode in {"selected_window", "follow_active_window"}:
        return supports_window_capture() and supports_window_tracking()
    return False


def raise_process_priority():
    """Put this process above ordinary applications. Never lower a class chosen outside.

    Control pulses and frames have deadlines. Task Scheduler starts its jobs *below*
    normal by default, so a busy application can starve the process that controls it.
    Windows does not pass this class on to children: every entry point calls it.
    """
    if current_platform() != "windows":
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetPriorityClass.argtypes = [wintypes.HANDLE]
    kernel.GetPriorityClass.restype = wintypes.DWORD
    kernel.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    process = kernel.GetCurrentProcess()
    if kernel.GetPriorityClass(process) not in (0x20, 0x40, 0x4000):  # normal, idle, below normal
        return False
    return bool(kernel.SetPriorityClass(process, 0x8000))  # ABOVE_NORMAL_PRIORITY_CLASS
