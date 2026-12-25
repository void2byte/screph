"""Capture-owned Qt presentation of the Qt-free desktop availability policy."""

from PySide6.QtCore import QCoreApplication

from screph_process.platform_support import screen_capture_unavailable_reason_code, supports_live_source_capture


def screen_capture_unavailable_message() -> str:
    reason = screen_capture_unavailable_reason_code()
    if reason is None:
        return ""
    if reason == "wayland":
        return QCoreApplication.translate(
            "CapturePlatformAvailability",
            "Захват рабочего стола Wayland пока не реализован; требуется сеанс X11.",
        )
    if reason == "missing_x11_display":
        return QCoreApplication.translate(
            "CapturePlatformAvailability",
            "Для захвата рабочего стола Linux требуется доступный X11 DISPLAY.",
        )
    return QCoreApplication.translate(
        "CapturePlatformAvailability",
        "Захват рабочего стола не поддерживается на этой платформе",
    )


def live_source_unavailable_message() -> str:
    if supports_live_source_capture():
        return ""
    return QCoreApplication.translate(
        "CapturePlatformAvailability",
        "Захват камеры и URL-потока доступен в Windows и Linux.",
    )
