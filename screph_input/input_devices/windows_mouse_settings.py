#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Inspect and optionally normalize Windows mouse settings for Arduino movement."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Callable

from ctypes import wintypes

try:
    import winreg
except ImportError:  # pragma: no cover - Windows-only module.
    winreg = None  # type: ignore[assignment]


logger = logging.getLogger("WindowsMouseSettings")

SPI_GETMOUSE = 0x0003
SPI_SETMOUSE = 0x0004
SPI_GETMOUSESPEED = 0x0070
SPI_SETMOUSESPEED = 0x0071
SPI_GETMOUSETRAILS = 0x005E
SPI_GETSNAPTODEFBUTTON = 0x005F
SPI_SETSNAPTODEFBUTTON = 0x0060
SM_SWAPBUTTON = 23

SPIF_UPDATEINIFILE = 0x0001
SPIF_SENDCHANGE = 0x0002

NEUTRAL_POINTER_SPEED = 10
NEUTRAL_MOUSE_THRESHOLDS = (0, 0, 0)
MOUSE_REGISTRY_PATH = r"Control Panel\Mouse"
MOUSE_REGISTRY_VALUES = (
    "MouseSensitivity",
    "MouseSpeed",
    "MouseThreshold1",
    "MouseThreshold2",
    "SnapToDefaultButton",
    "MouseTrails",
)


class WindowsMouseSettingsError(RuntimeError):
    """Raised when Windows mouse settings cannot be queried or changed."""


@dataclass(frozen=True)
class WindowsMouseSettingsSnapshot:
    """Current Windows settings that can alter relative mouse movement."""

    pointer_speed: int
    threshold1: int
    threshold2: int
    acceleration_level: int
    snap_to_default_button: bool
    mouse_trails: int
    swapped_buttons: bool
    registry_values: dict[str, str | int | None]
    captured_at_utc: str

    @property
    def acceleration_enabled(self) -> bool:
        return self.acceleration_level != 0

    @property
    def is_neutral_for_arduino(self) -> bool:
        return (
            self.pointer_speed == NEUTRAL_POINTER_SPEED
            and (self.threshold1, self.threshold2, self.acceleration_level)
            == NEUTRAL_MOUSE_THRESHOLDS
            and not self.snap_to_default_button
        )

    def signature(self) -> tuple[Any, ...]:
        return (
            self.pointer_speed,
            self.threshold1,
            self.threshold2,
            self.acceleration_level,
            self.snap_to_default_button,
            self.mouse_trails,
            self.swapped_buttons,
            tuple(sorted(self.registry_values.items())),
        )


@dataclass(frozen=True)
class TrajectoryTuningData:
    """Data the trajectory layer can use before sending relative HID deltas."""

    safe_for_direct_relative_arduino: bool
    pointer_speed: int
    pointer_speed_scale_hint: float
    inverse_pointer_speed_scale_hint: float
    threshold1: int
    threshold2: int
    acceleration_level: int
    max_step: tuple[int, int] | None
    max_step_acceleration_multiplier: int | None
    max_step_triggers_acceleration: bool | None
    recommended_settings: dict[str, Any]
    blocking_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    notes: tuple[str, ...]

    def signature(self) -> tuple[Any, ...]:
        return (
            self.safe_for_direct_relative_arduino,
            self.pointer_speed,
            self.threshold1,
            self.threshold2,
            self.acceleration_level,
            self.max_step,
            self.max_step_acceleration_multiplier,
            self.max_step_triggers_acceleration,
            self.blocking_reasons,
            self.warnings,
        )


@dataclass(frozen=True)
class MouseSettingsChange:
    before: WindowsMouseSettingsSnapshot
    after: WindowsMouseSettingsSnapshot
    changed: bool


def _require_windows() -> None:
    if os.name != "nt":
        raise WindowsMouseSettingsError("Windows mouse settings are available on Windows only")


@lru_cache(maxsize=1)
def _user32() -> ctypes.WinDLL:
    _require_windows()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SystemParametersInfoW.argtypes = [
        wintypes.UINT,
        wintypes.UINT,
        wintypes.LPVOID,
        wintypes.UINT,
    ]
    user32.SystemParametersInfoW.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    return user32


def _raise_last_error(action_name: str) -> None:
    error_code = ctypes.get_last_error()
    if error_code:
        raise WindowsMouseSettingsError(
            f"{action_name} failed with WinError {error_code}: "
            f"{ctypes.FormatError(error_code)}"
        )
    raise WindowsMouseSettingsError(f"{action_name} failed")


def _spi_get_int(action: int, action_name: str) -> int:
    value = ctypes.c_int()
    if not _user32().SystemParametersInfoW(action, 0, ctypes.byref(value), 0):
        _raise_last_error(action_name)
    return int(value.value)


def _spi_get_bool(action: int, action_name: str) -> bool:
    value = wintypes.BOOL()
    if not _user32().SystemParametersInfoW(action, 0, ctypes.byref(value), 0):
        _raise_last_error(action_name)
    return bool(value.value)


def _spi_get_mouse_thresholds() -> tuple[int, int, int]:
    values = (ctypes.c_int * 3)()
    if not _user32().SystemParametersInfoW(SPI_GETMOUSE, 0, ctypes.byref(values), 0):
        _raise_last_error("SPI_GETMOUSE")
    return int(values[0]), int(values[1]), int(values[2])


def read_mouse_registry_values() -> dict[str, str | int | None]:
    """Read HKCU mouse values for diagnostics and mismatch detection."""

    _require_windows()
    if winreg is None:
        raise WindowsMouseSettingsError("winreg is unavailable")
    result: dict[str, str | int | None] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MOUSE_REGISTRY_PATH) as key:
            for name in MOUSE_REGISTRY_VALUES:
                try:
                    raw_value, _value_type = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    result[name] = None
                    continue
                result[name] = raw_value
    except OSError as exc:
        raise WindowsMouseSettingsError(
            f"Cannot read HKCU\\{MOUSE_REGISTRY_PATH}"
        ) from exc
    return result


def read_current_settings() -> WindowsMouseSettingsSnapshot:
    """Return a complete snapshot of Windows settings relevant to cursor motion."""

    threshold1, threshold2, acceleration_level = _spi_get_mouse_thresholds()
    pointer_speed = _spi_get_int(SPI_GETMOUSESPEED, "SPI_GETMOUSESPEED")
    snap_to_default_button = _spi_get_bool(
        SPI_GETSNAPTODEFBUTTON, "SPI_GETSNAPTODEFBUTTON"
    )
    mouse_trails = _spi_get_int(SPI_GETMOUSETRAILS, "SPI_GETMOUSETRAILS")
    swapped_buttons = bool(_user32().GetSystemMetrics(SM_SWAPBUTTON))
    registry_values = read_mouse_registry_values()
    return WindowsMouseSettingsSnapshot(
        pointer_speed=pointer_speed,
        threshold1=threshold1,
        threshold2=threshold2,
        acceleration_level=acceleration_level,
        snap_to_default_button=snap_to_default_button,
        mouse_trails=mouse_trails,
        swapped_buttons=swapped_buttons,
        registry_values=registry_values,
        captured_at_utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
    )


def acceleration_multiplier_for_delta(
    snapshot: WindowsMouseSettingsSnapshot, dx: int, dy: int
) -> int:
    """Estimate the acceleration multiplier documented for relative mouse deltas."""

    multiplier = 1
    if snapshot.acceleration_level == 0:
        return multiplier
    if abs(dx) > snapshot.threshold1 or abs(dy) > snapshot.threshold1:
        multiplier *= 2
    if snapshot.acceleration_level == 2 and (
        abs(dx) > snapshot.threshold2 or abs(dy) > snapshot.threshold2
    ):
        multiplier *= 2
    return multiplier


def build_trajectory_tuning_data(
    snapshot: WindowsMouseSettingsSnapshot,
    max_step: tuple[int, int] | None = None,
) -> TrajectoryTuningData:
    """Build explicit trajectory warnings and scale hints for Arduino HID deltas."""

    blocking_reasons: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if snapshot.pointer_speed != NEUTRAL_POINTER_SPEED:
        blocking_reasons.append(
            f"Windows pointer speed is {snapshot.pointer_speed}; neutral value is 10"
        )
    if snapshot.acceleration_enabled:
        blocking_reasons.append(
            "Windows pointer acceleration / Enhance pointer precision is enabled "
            f"(thresholds={snapshot.threshold1},{snapshot.threshold2}, "
            f"level={snapshot.acceleration_level})"
        )
    elif snapshot.threshold1 or snapshot.threshold2:
        warnings.append(
            "Mouse acceleration thresholds are non-zero, but acceleration level is 0"
        )
    if snapshot.snap_to_default_button:
        blocking_reasons.append(
            "Snap To default button is enabled and can move the cursor unexpectedly"
        )
    if snapshot.swapped_buttons:
        warnings.append("Primary and secondary mouse buttons are swapped")
    if snapshot.mouse_trails > 1:
        warnings.append(
            f"Mouse trails are enabled ({snapshot.mouse_trails}); this is visual only"
        )

    max_step_multiplier: int | None = None
    max_step_triggers: bool | None = None
    if max_step is not None:
        max_step_multiplier = acceleration_multiplier_for_delta(
            snapshot, max_step[0], max_step[1]
        )
        max_step_triggers = max_step_multiplier > 1
        if max_step_triggers:
            blocking_reasons.append(
                f"Current trajectory max step {max_step} triggers Windows acceleration "
                f"multiplier x{max_step_multiplier}"
            )

    pointer_speed_scale_hint = snapshot.pointer_speed / float(NEUTRAL_POINTER_SPEED)
    inverse_hint = (
        NEUTRAL_POINTER_SPEED / float(snapshot.pointer_speed)
        if snapshot.pointer_speed > 0
        else 1.0
    )
    notes.append(
        "pointer_speed_scale_hint is a coarse hint; exact non-neutral scaling should "
        "be measured empirically before modifying trajectories"
    )
    if snapshot.acceleration_enabled:
        notes.append(
            "Relative input disables Enhance pointer precision and verifies the "
            "result before movement; an acceleration model is not used"
        )

    return TrajectoryTuningData(
        safe_for_direct_relative_arduino=not blocking_reasons,
        pointer_speed=snapshot.pointer_speed,
        pointer_speed_scale_hint=pointer_speed_scale_hint,
        inverse_pointer_speed_scale_hint=inverse_hint,
        threshold1=snapshot.threshold1,
        threshold2=snapshot.threshold2,
        acceleration_level=snapshot.acceleration_level,
        max_step=max_step,
        max_step_acceleration_multiplier=max_step_multiplier,
        max_step_triggers_acceleration=max_step_triggers,
        recommended_settings={
            "pointer_speed": NEUTRAL_POINTER_SPEED,
            "mouse_thresholds": list(NEUTRAL_MOUSE_THRESHOLDS),
            "snap_to_default_button": False,
        },
        blocking_reasons=tuple(blocking_reasons),
        warnings=tuple(warnings),
        notes=tuple(notes),
    )


def _spi_flags(update_user_profile: bool, broadcast_change: bool) -> int:
    flags = 0
    if update_user_profile:
        flags |= SPIF_UPDATEINIFILE
    if broadcast_change:
        flags |= SPIF_SENDCHANGE
    return flags


def set_pointer_speed(
    speed: int = NEUTRAL_POINTER_SPEED,
    *,
    update_user_profile: bool = True,
    broadcast_change: bool = True,
) -> None:
    if not 1 <= int(speed) <= 20:
        raise ValueError(f"Pointer speed must be in range 1..20, got {speed}")
    flags = _spi_flags(update_user_profile, broadcast_change)
    if not _user32().SystemParametersInfoW(
        SPI_SETMOUSESPEED, 0, ctypes.c_void_p(int(speed)), flags
    ):
        _raise_last_error("SPI_SETMOUSESPEED")


def set_mouse_thresholds(
    threshold1: int = 0,
    threshold2: int = 0,
    acceleration_level: int = 0,
    *,
    update_user_profile: bool = True,
    broadcast_change: bool = True,
) -> None:
    if acceleration_level not in (0, 1, 2):
        raise ValueError(
            f"Mouse acceleration level must be 0, 1, or 2, got {acceleration_level}"
        )
    values = (ctypes.c_int * 3)(
        int(threshold1), int(threshold2), int(acceleration_level)
    )
    flags = _spi_flags(update_user_profile, broadcast_change)
    if not _user32().SystemParametersInfoW(SPI_SETMOUSE, 0, ctypes.byref(values), flags):
        _raise_last_error("SPI_SETMOUSE")


def set_snap_to_default_button(
    enabled: bool,
    *,
    update_user_profile: bool = True,
    broadcast_change: bool = True,
) -> None:
    flags = _spi_flags(update_user_profile, broadcast_change)
    if not _user32().SystemParametersInfoW(
        SPI_SETSNAPTODEFBUTTON, int(bool(enabled)), None, flags
    ):
        _raise_last_error("SPI_SETSNAPTODEFBUTTON")


def apply_recommended_settings(
    *,
    update_user_profile: bool = True,
    broadcast_change: bool = True,
) -> MouseSettingsChange:
    """Apply neutral settings for deterministic Arduino HID movement."""

    before = read_current_settings()
    set_pointer_speed(
        NEUTRAL_POINTER_SPEED,
        update_user_profile=update_user_profile,
        broadcast_change=broadcast_change,
    )
    set_mouse_thresholds(
        *NEUTRAL_MOUSE_THRESHOLDS,
        update_user_profile=update_user_profile,
        broadcast_change=broadcast_change,
    )
    set_snap_to_default_button(
        False,
        update_user_profile=update_user_profile,
        broadcast_change=broadcast_change,
    )
    after = read_current_settings()
    return MouseSettingsChange(
        before=before, after=after, changed=before.signature() != after.signature()
    )


def ensure_pointer_acceleration_disabled() -> WindowsMouseSettingsSnapshot:
    """Execution policy: disable EPP persistently before relative movement.

    Readiness probes remain read-only. Pointer speed and other user settings
    are preserved; this operation changes only acceleration and its thresholds.
    """
    before = read_current_settings()
    if not before.acceleration_enabled:
        return before
    set_mouse_thresholds(*NEUTRAL_MOUSE_THRESHOLDS)
    after = read_current_settings()
    if after.acceleration_enabled:
        raise WindowsMouseSettingsError(
            "Windows did not disable Enhance pointer precision; relative input is blocked"
        )
    logger.info("Disabled Windows Enhance pointer precision before relative input")
    return after


def format_user_report(
    snapshot: WindowsMouseSettingsSnapshot,
    tuning: TrajectoryTuningData | None = None,
) -> str:
    if tuning is None:
        tuning = build_trajectory_tuning_data(snapshot)
    lines = [
        "Windows mouse settings:",
        f"  pointer_speed={snapshot.pointer_speed} (recommended 10)",
        (
            "  thresholds="
            f"({snapshot.threshold1}, {snapshot.threshold2}), "
            f"acceleration_level={snapshot.acceleration_level}"
        ),
        f"  snap_to_default_button={snapshot.snap_to_default_button}",
        f"  swapped_buttons={snapshot.swapped_buttons}",
        f"  mouse_trails={snapshot.mouse_trails}",
        f"  safe_for_direct_relative_arduino={tuning.safe_for_direct_relative_arduino}",
        f"  inverse_pointer_speed_scale_hint={tuning.inverse_pointer_speed_scale_hint:.3f}",
    ]
    if tuning.blocking_reasons:
        lines.append("Blocking reasons:")
        lines.extend(f"  - {item}" for item in tuning.blocking_reasons)
    if tuning.warnings:
        lines.append("Warnings:")
        lines.extend(f"  - {item}" for item in tuning.warnings)
    return "\n".join(lines)


class WindowsMouseSettingsMonitor:
    """Polling monitor for settings changes during an automation run."""

    def __init__(self, interval_seconds: float = 1.0) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.interval_seconds = float(interval_seconds)
        self._last_snapshot: WindowsMouseSettingsSnapshot | None = None

    @property
    def last_snapshot(self) -> WindowsMouseSettingsSnapshot | None:
        return self._last_snapshot

    def poll_once(self) -> tuple[WindowsMouseSettingsSnapshot, bool]:
        snapshot = read_current_settings()
        changed = (
            self._last_snapshot is None
            or snapshot.signature() != self._last_snapshot.signature()
        )
        self._last_snapshot = snapshot
        return snapshot, changed

    def watch(
        self,
        callback: Callable[[WindowsMouseSettingsSnapshot, TrajectoryTuningData], None],
        *,
        stop_event: threading.Event | None = None,
        max_events: int | None = None,
    ) -> None:
        emitted = 0
        while stop_event is None or not stop_event.is_set():
            snapshot, changed = self.poll_once()
            if changed:
                callback(snapshot, build_trajectory_tuning_data(snapshot))
                emitted += 1
                if max_events is not None and emitted >= max_events:
                    return
            time.sleep(self.interval_seconds)


def to_json_payload(
    snapshot: WindowsMouseSettingsSnapshot,
    tuning: TrajectoryTuningData | None = None,
) -> dict[str, Any]:
    if tuning is None:
        tuning = build_trajectory_tuning_data(snapshot)
    return {"snapshot": asdict(snapshot), "tuning": asdict(tuning)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print JSON diagnostics")
    parser.add_argument(
        "--apply-recommended",
        action="store_true",
        help="Set pointer speed 10, disable acceleration, disable snap-to default",
    )
    parser.add_argument(
        "--require-recommended",
        action="store_true",
        help="Exit with code 2 if settings are not neutral for Arduino movement",
    )
    args = parser.parse_args(argv)

    if args.apply_recommended:
        change = apply_recommended_settings()
        payload = {
            "before": to_json_payload(change.before),
            "after": to_json_payload(change.after),
            "changed": change.changed,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("Applied recommended Windows mouse settings")
            print(format_user_report(change.after))
        return 0

    snapshot = read_current_settings()
    tuning = build_trajectory_tuning_data(snapshot)
    if args.json:
        print(json.dumps(to_json_payload(snapshot, tuning), ensure_ascii=False, indent=2))
    else:
        print(format_user_report(snapshot, tuning))
    if args.require_recommended and not tuning.safe_for_direct_relative_arduino:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
