"""X11 monitor geometry; never substitute a disappeared selected target."""

from __future__ import annotations

import os
from dataclasses import dataclass

from screph_process.linux_x11 import X11Connection, X11Error, monitors
from screph_process.platform_support import is_linux_x11_session, screen_capture_unavailable_reason
from .contracts import CaptureBackendUnavailableError, CaptureTargetUnavailableError, PhysicalRect
from screph_process.messages import translate


@dataclass(frozen=True, slots=True)
class X11MonitorInfo:
    device_name: str
    rect: PhysicalRect
    primary: bool = False


def monitor_device_name(rect: PhysicalRect) -> str:
    # Saved selections bind DISPLAY and the exact geometry: a monitor that moved
    # or changed its mode must be chosen again, whatever its connector is called.
    return f"x11:{os.environ.get('DISPLAY', '')}:{rect.left},{rect.top},{rect.width},{rect.height}"


def enumerate_monitors(*, connection_factory=X11Connection) -> list[X11MonitorInfo]:
    if not is_linux_x11_session():
        raise CaptureBackendUnavailableError(screen_capture_unavailable_reason())
    try:
        x11 = connection_factory()
        try:
            found = [(PhysicalRect(*rect), primary) for _name, rect, primary in monitors(x11)]
        finally:
            x11.close()
    except X11Error as exc:
        raise CaptureBackendUnavailableError(translate(
            "CaptureMessages",
            "Не удалось открыть X11 DISPLAY для списка мониторов: {exc}",
        ).format(exc=exc)) from exc
    return [X11MonitorInfo(monitor_device_name(rect), rect, primary) for rect, primary in found]


def get_monitor_by_device_name(device_name: str) -> X11MonitorInfo:
    for monitor in enumerate_monitors():
        if monitor.device_name == device_name:
            return monitor
    raise CaptureTargetUnavailableError(translate(
        "CaptureMessages",
        "Монитор {device_name!r} недоступен или его геометрия изменилась; выберите монитор "
        "заново.",
    ).format(device_name=device_name))
