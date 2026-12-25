"""Platform routing for desktop monitor targets."""

from screph_process.platform_support import current_platform, screen_capture_unavailable_reason
from .contracts import CaptureBackendUnavailableError, CaptureTargetUnavailableError, PhysicalRect


def _monitor_provider():
    platform = current_platform()
    if platform == "windows":
        from . import win32_targets
        return win32_targets
    if platform == "linux":
        from . import x11_targets
        return x11_targets
    raise CaptureBackendUnavailableError(screen_capture_unavailable_reason())


def enumerate_monitors(**options):
    return _monitor_provider().enumerate_monitors(**options)


def get_monitor_by_device_name(device_name: str):
    return _monitor_provider().get_monitor_by_device_name(device_name)


def get_monitor_for_physical_rect(rect: PhysicalRect):
    """Use native monitor bounds and physical window pixels, never Qt DPR guesses."""
    def intersection_area(monitor):
        bounds = monitor.rect
        width = max(0, min(rect.left + rect.width, bounds.left + bounds.width) - max(rect.left, bounds.left))
        height = max(0, min(rect.top + rect.height, bounds.top + bounds.height) - max(rect.top, bounds.top))
        return width * height

    monitors = enumerate_monitors()
    monitor = max(monitors, key=intersection_area, default=None)
    if monitor is None or intersection_area(monitor) == 0:
        raise CaptureTargetUnavailableError("window_monitor_unavailable")
    return monitor
