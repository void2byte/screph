"""Finite lazy composition of the native window provider and async owner."""
from __future__ import annotations

from functools import partial

from screph_process.platform_support import current_platform, is_linux_x11_session

from .contracts import CaptureBackendUnavailableError, PixelFormat
from .window_capture_session import WindowCaptureSession


def _win32_provider(*, output_format: PixelFormat = "bgra8"):
    # This function is invoked only by WindowCaptureSession's worker.
    from .win32_window_provider import Win32WindowProvider
    return Win32WindowProvider(output_format=output_format)


def _x11_provider(*, output_format: PixelFormat = "bgra8"):
    from .x11_window_provider import X11WindowProvider
    return X11WindowProvider(output_format=output_format)


class _UnavailableProvider:
    error_codes = frozenset({"window_platform_unavailable"})
    authority = None

    def open(self, **_options):
        error = CaptureBackendUnavailableError("window_platform_unavailable")
        error.code = "window_platform_unavailable"
        raise error

    def close(self, **_options):
        return True


def create_window_capture_session(*, provider_factory=None, output_format: PixelFormat = "bgra8") -> WindowCaptureSession:
    """Create an inert owner. Native providers can project shared BGRA rows straight to BGR."""
    if output_format not in ("bgra8", "bgr8") or (provider_factory is not None and output_format != "bgra8"):
        raise ValueError("Only native providers support window format selection")
    factory = provider_factory
    if factory is None:
        platform = current_platform()
        factory = (_win32_provider if platform == "windows"
                   else _x11_provider if platform == "linux" and is_linux_x11_session()
                   else _UnavailableProvider)
        if output_format == "bgr8" and factory is not _UnavailableProvider:
            factory = partial(factory, output_format=output_format)
    return WindowCaptureSession(provider_factory=factory)
