"""Screph Capture Library: window and desktop frames without Qt.

Window capture runs in a helper process (``win32_window_worker`` on Windows,
``x11_window_worker`` on Linux) owned through ``screph_process``; frames reach
the caller as ``FramePacket`` (default BGRA8, opt-in dense BGR8). Desktop capture (monitor or region)
uses ``DesktopCaptureSession``. Submodules import lazily; the public entry
points are re-exported here.
"""

from __future__ import annotations

from importlib import import_module

_EXPORTS = {
    "create_window_capture_session": ("window_provider_factory", "create_window_capture_session"),
    "WindowCaptureSession": ("window_capture_session", "WindowCaptureSession"),
    "MAX_WINDOW_SESSION_TIMEOUT": ("window_capture_session", "MAX_WINDOW_SESSION_TIMEOUT"),
    "DesktopCaptureSession": ("desktop_capture_session", "DesktopCaptureSession"),
    "FramePacket": ("contracts", "FramePacket"),
    "PhysicalRect": ("contracts", "PhysicalRect"),
    "CaptureTarget": ("contracts", "CaptureTarget"),
    "CaptureCapabilities": ("contracts", "CaptureCapabilities"),
    "CaptureBackendError": ("contracts", "CaptureBackendError"),
    "CaptureBackendUnavailableError": ("contracts", "CaptureBackendUnavailableError"),
    "CaptureTargetUnavailableError": ("contracts", "CaptureTargetUnavailableError"),
    "CaptureFramePendingError": ("contracts", "CaptureFramePendingError"),
    "WindowFrame": ("window_contracts", "WindowFrame"),
    "WindowInfo": ("window_contracts", "WindowInfo"),
    "WindowReference": ("window_target", "WindowReference"),
    "WindowHint": ("window_target", "WindowHint"),
    "enumerate_monitors": ("desktop_targets", "enumerate_monitors"),
    "get_window_client_rect": ("win32_targets", "get_window_client_rect"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name):
    try:
        module_name, attribute = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    return getattr(import_module(f"{__name__}.{module_name}"), attribute)
