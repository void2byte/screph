"""Passive readiness checks for GUI actuation backends.

The preflight never emits keyboard or mouse input and never installs drivers.
It qualifies the explicitly selected backend's dependency closure and then checks
that its configured device endpoint is currently visible.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Any, Mapping, Optional

from .actuation import ActuationMode
from .backend_qualification import qualify_gui_input_backend
from .backend_profiles import (
    GuiInputBackendProbeKind,
    GuiInputBackendProfile,
    get_gui_input_backend_profile,
)


@dataclass(frozen=True, slots=True)
class GuiActuationPreflight:
    mode: ActuationMode
    ready: bool
    backend: Optional[str]
    detail: str
    repair_hint: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["mode"] = self.mode.value
        return payload


def _parse_bool(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _setting_int(settings: Mapping[str, Any], key: str) -> int:
    raw = settings.get(key)
    return int(raw, 0) if isinstance(raw, str) else int(raw)


def _failed(
    *,
    mode: ActuationMode,
    backend: Optional[str],
    detail: str,
    repair_hint: Optional[str] = None,
) -> GuiActuationPreflight:
    return GuiActuationPreflight(
        mode=mode,
        ready=False,
        backend=backend,
        detail=detail,
        repair_hint=repair_hint,
    )


def _probe_hid_control_device(
    mode: ActuationMode,
    profile: GuiInputBackendProfile,
    settings: Mapping[str, Any],
) -> Optional[GuiActuationPreflight]:
    from screph_input.input_devices.hid_transport import (
        HidDeviceSelector, HidTransportError, resolve_hid_control_device,
    )

    try:
        resolve_hid_control_device(HidDeviceSelector.from_settings(settings))
    except (HidTransportError, ValueError, TypeError) as exc:
        return _failed(mode=mode, backend=profile.backend_id, detail=str(exc),
                       repair_hint=profile.device_repair_hint)
    return None


def _probe_serial_port(
    mode: ActuationMode,
    profile: GuiInputBackendProfile,
    settings: Mapping[str, Any],
) -> Optional[GuiActuationPreflight]:
    from screph_input.input_devices.serial_transport import available_ports, serial_port_identity

    configured_port = str(settings.get("port") or "").strip()
    if not configured_port:
        return _failed(
            mode=mode,
            backend=profile.backend_id,
            detail="Arduino serial port is not configured",
            repair_hint="Select and save an Arduino serial port.",
        )
    available_names = {
        serial_port_identity(str(item.get("port") or "").strip()) for item in available_ports()
    }
    if serial_port_identity(configured_port) in available_names:
        return None
    return _failed(
        mode=mode,
        backend=profile.backend_id,
        detail=f"configured Arduino serial port {configured_port!r} is not available",
        repair_hint=profile.device_repair_hint,
    )


def _probe_faker_input_device(
    mode: ActuationMode,
    profile: GuiInputBackendProfile,
    _settings: Mapping[str, Any],
) -> Optional[GuiActuationPreflight]:
    from screph_input.input_devices.faker_input import (
        FakerInputInputEmulator,
    )


    if FakerInputInputEmulator().available_devices():
        return None
    return _failed(
        mode=mode,
        backend=profile.backend_id,
        detail="FakerInput virtual HID device is not ready",
        repair_hint=profile.device_repair_hint,
    )


def _probe_uinput_device(mode, profile, _settings):
    from screph_input.input_devices.linux_uinput import probe_uinput
    probe = probe_uinput()
    if not probe.ready:
        return _failed(mode=mode, backend=profile.backend_id, detail=probe.detail,
                       repair_hint=profile.device_repair_hint)
    return None


def _probe_native_driver_device(mode, profile, _settings):
    from screph_input.windows_native.driver_devices import probe_driver_device_paths
    ready, detail = probe_driver_device_paths(profile.backend_id)
    if not ready:
        return _failed(mode=mode, backend=profile.backend_id, detail=detail,
                       repair_hint=profile.device_repair_hint)
    return None


_DEVICE_PROBES = MappingProxyType(
    {
        GuiInputBackendProbeKind.HID_CONTROL: _probe_hid_control_device,
        GuiInputBackendProbeKind.SERIAL_PORT: _probe_serial_port,
        GuiInputBackendProbeKind.FAKER_INPUT_DEVICE: _probe_faker_input_device,
        GuiInputBackendProbeKind.UINPUT_DEVICE: _probe_uinput_device,
        GuiInputBackendProbeKind.NATIVE_DRIVER_DEVICE: _probe_native_driver_device,
    }
)


def preflight_gui_actuation(
    config: Optional[Mapping[str, Any]] = None,
    *,
    require_live_approval: bool = True,
    _settings: Optional[Mapping[str, Any]] = None,
) -> GuiActuationPreflight:
    """Check actuation readiness without generating input side effects."""

    config = config or {}
    requested = (
        config.get("actuation_mode")
        or os.getenv("AM_ACTUATION_MODE")
        or ActuationMode.DISABLED.value
    )
    try:
        mode = ActuationMode(str(requested).strip().lower())
    except ValueError:
        return _failed(
            mode=ActuationMode.DISABLED,
            backend=None,
            detail=f"unknown GUI actuation mode: {requested!r}",
        )

    if mode in {ActuationMode.DISABLED, ActuationMode.RECORD}:
        return GuiActuationPreflight(
            mode=mode,
            ready=True,
            backend=None,
            detail=f"{mode.value} mode does not use an input backend",
        )

    approved = _parse_bool(
        config.get("allow_live_actuation")
        if "allow_live_actuation" in config
        else os.getenv("AM_ALLOW_LIVE_ACTUATION")
    )
    if require_live_approval and not approved:
        return _failed(
            mode=mode,
            backend=None,
            detail="live GUI actuation was not approved by the caller",
            repair_hint="Select live mode explicitly and confirm it in Automation Manager.",
        )

    try:
        from .settings import load_input_emulation_settings
        from .backend_selection import apply_process_backend

        # An explicit process backend selection (made by the program before
        # input) applies to passive checks too; persistent settings stay bases.
        settings = apply_process_backend(
            dict(_settings) if _settings is not None else load_input_emulation_settings(allow_missing=False))
        backend = str(settings.get("connection_mode") or "").strip().lower()
    except Exception as exc:
        return _failed(
            mode=mode,
            backend=None,
            detail=f"cannot load input backend settings: {exc}",
            repair_hint="Open Input Emulation settings, select a backend, and save it.",
        )

    try:
        profile = get_gui_input_backend_profile(backend)
    except KeyError:
        return _failed(
            mode=mode,
            backend=backend or None,
            detail=f"unsupported input backend: {backend!r}",
            repair_hint="Select a supported input backend and save the settings.",
        )

    # A program may restrict its authorized transports, but cannot select one.
    # LiveGuiActuator calls this gate with the same frozen settings used by
    # InputActions for every operation, before device initialization or input.
    if "allowed_input_backends" in config:
        allowed = config["allowed_input_backends"]
        if (not isinstance(allowed, (list, tuple)) or not allowed
                or any(not isinstance(item, str) for item in allowed)):
            return _failed(mode=mode, backend=backend,
                           detail="allowed_input_backends must be a non-empty list of backend IDs")
        try:
            for item in allowed:
                if get_gui_input_backend_profile(item).backend_id != item:
                    raise KeyError(item)
        except KeyError:
            return _failed(mode=mode, backend=backend,
                           detail="allowed_input_backends contains an unsupported backend ID")
        if backend not in allowed:
            return _failed(mode=mode, backend=backend,
                           detail="the selected input backend is not authorized for this program",
                           repair_hint="Select an authorized backend in Input Emulation settings.")

    try:
        qualification = qualify_gui_input_backend(profile)
        if not qualification.ready:
            first_issue = qualification.issues[0]
            return _failed(
                mode=mode,
                backend=profile.backend_id,
                detail=(f"input backend package is not ready: {first_issue.detail}"),
                repair_hint=first_issue.repair_hint,
            )
        if sys.platform.startswith("linux"):
            from screph_input.input_devices.linux_desktop import require_x11_session
            require_x11_session()
        probe = _DEVICE_PROBES[profile.probe_kind]
        device_failure = probe(mode, profile, settings)
        if device_failure is not None:
            return device_failure
    except Exception as exc:
        return _failed(
            mode=mode,
            backend=profile.backend_id,
            detail=f"input backend preflight failed: {exc}",
            repair_hint=profile.device_repair_hint,
        )

    return GuiActuationPreflight(
        mode=mode,
        ready=True,
        backend=profile.backend_id,
        detail=(
            f"input backend {profile.backend_id!r} endpoints are visible; "
            "execution still requires an authorized open and protocol handshake"
            if profile.probe_kind == GuiInputBackendProbeKind.NATIVE_DRIVER_DEVICE
            else f"input backend {profile.backend_id!r} is ready"
        ),
    )


def inspect_gui_actuation_readiness(
    mode: ActuationMode,
) -> GuiActuationPreflight:
    """Inspect a selected mode without treating inspection as live approval."""

    normalized_mode = ActuationMode(mode)
    return preflight_gui_actuation(
        {
            "actuation_mode": normalized_mode.value,
            "allow_live_actuation": normalized_mode is ActuationMode.LIVE,
        },
        require_live_approval=False,
    )


def main() -> int:
    inspection_only = _parse_bool(os.getenv("AM_PREFLIGHT_INSPECTION_ONLY"))
    report = preflight_gui_actuation(
        require_live_approval=not inspection_only,
    )
    print(json.dumps(report.as_dict(), ensure_ascii=False), flush=True)
    return 0 if report.ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
