"""Backend requirements for the Screph Input Emulation Library.

The input emulation library owns these fixed shipped-backend profiles and uses
them to qualify the implementation selected in the user settings.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from types import MappingProxyType
from typing import Mapping
import sys

GUI_INPUT_BACKEND_HID = "hid"
GUI_INPUT_BACKEND_SERIAL = "serial"
GUI_INPUT_BACKEND_FAKER_INPUT = "faker_input"
GUI_INPUT_BACKEND_UINPUT = "uinput"
GUI_INPUT_BACKEND_VHF = "vhf"
GUI_INPUT_BACKEND_PS2_FILTER = "ps2_filter"

# Resources ship inside the library package: paths are relative to it.
_INPUT_LIBRARY_RESOURCE_ROOT: tuple[str, ...] = ()
# Shared input behaviour and physical desktop coordinates do not require Qt.
# Serial uses bounded native writes; Qt is confined to settings/test widgets.
_COMMON_IMPORTS = (
    "defusedxml",
    "win32api",
    "win32con",
    "win32file",
)
# All live backends load the trajectory corpus during initialization/movement.
_MOUSE_TRACK_RESOURCE = "MouseMoveData.xml"


class GuiInputBackendProbeKind(str, Enum):
    """Closed set of passive device probes implemented by the input emulation library."""

    HID_CONTROL = "hid_control"
    SERIAL_PORT = "serial_port"
    FAKER_INPUT_DEVICE = "faker_input_device"
    UINPUT_DEVICE = "uinput_device"
    NATIVE_DRIVER_DEVICE = "native_driver_device"


@dataclass(frozen=True, slots=True)
class GuiInputBackendProfile:
    """Static launch/package requirements for one GUI input backend."""

    backend_id: str
    title: str
    probe_kind: GuiInputBackendProbeKind
    python_imports: tuple[str, ...]
    runtime_resources: tuple[str, ...]
    setup_resources: tuple[str, ...]
    dependency_repair_hint: str
    device_repair_hint: str
    platforms: tuple[str, ...] = ("win32", "linux")

    def __post_init__(self) -> None:
        if not self.backend_id or self.backend_id != self.backend_id.strip().lower():
            raise ValueError(f"Invalid GUI input backend id: {self.backend_id!r}")
        if not self.title.strip():
            raise ValueError("GUI input backend title cannot be empty")
        for field_name, values in (
            ("python_imports", self.python_imports),
            ("runtime_resources", self.runtime_resources),
            ("setup_resources", self.setup_resources),
            ("platforms", self.platforms),
        ):
            if len(values) != len(set(values)) or any(not value for value in values):
                raise ValueError(
                    f"GUI input backend {self.backend_id!r} has invalid {field_name}"
                )
        if not self.platforms or set(self.platforms) - {"win32", "linux"}:
            raise ValueError(f"Invalid input backend platforms: {self.platforms!r}")

    @property
    def resource_root(self) -> tuple[str, ...]:
        return _INPUT_LIBRARY_RESOURCE_ROOT


_PROFILES = (
    GuiInputBackendProfile(
        backend_id=GUI_INPUT_BACKEND_HID,
        title="Arduino HID bridge",
        probe_kind=GuiInputBackendProbeKind.HID_CONTROL,
        python_imports=(
            *_COMMON_IMPORTS,
            "hid",
            "screph_input.input_devices.hid_protocol",
        ),
        runtime_resources=(_MOUSE_TRACK_RESOURCE,),
        setup_resources=(
            "arduino/avrdude/avrdude.conf",
            "arduino/avrdude/avrdude.exe",
            "arduino/leonardo_hid_bridge.ino.hex",
            "arduino/leonardo_hid_only.ino.hex",
            "arduino/leonardo_input_only.ino.hex",
        ),
        dependency_repair_hint=(
            "Repair script.runtime so pywin32, defusedxml, hidapi and the "
            "Screph Input Emulation Library are available."
        ),
        device_repair_hint=(
            "Connect the configured HID device or select another input backend."
        ),
    ),
    GuiInputBackendProfile(
        backend_id=GUI_INPUT_BACKEND_SERIAL,
        title="Arduino serial",
        probe_kind=GuiInputBackendProbeKind.SERIAL_PORT,
        python_imports=(
            *_COMMON_IMPORTS,
            "screph_input.input_devices.arduino_protocol",
        ),
        runtime_resources=(_MOUSE_TRACK_RESOURCE,),
        setup_resources=(
            "arduino/avrdude/avrdude.conf",
            "arduino/avrdude/avrdude.exe",
            "arduino/leonardo_input_emulate.ino.hex",
        ),
        dependency_repair_hint=(
            "Repair script.runtime so pywin32, defusedxml and "
            "the Screph Input Emulation Library are available."
        ),
        device_repair_hint="Reconnect the device or select an available port.",
    ),
    GuiInputBackendProfile(
        backend_id=GUI_INPUT_BACKEND_FAKER_INPUT,
        title="FakerInput Virtual HID",
        probe_kind=GuiInputBackendProbeKind.FAKER_INPUT_DEVICE,
        python_imports=(
            *_COMMON_IMPORTS,
            "screph_input.input_devices.faker_input",
        ),
        runtime_resources=(_MOUSE_TRACK_RESOURCE,),
        setup_resources=(
            "windows_native/native_driver/faker_input/"
            "FakerInput_Setup_0.1.1_x64.msi",
        ),
        dependency_repair_hint=(
            "Repair script.runtime so pywin32, defusedxml and the Screph Input "
            "Emulation Library are available."
        ),
        device_repair_hint=(
            "Open the Input Emulation lab and complete the signed driver setup."
        ),
        platforms=("win32",),
    ),
    GuiInputBackendProfile(
        backend_id=GUI_INPUT_BACKEND_UINPUT,
        title="Linux uinput",
        probe_kind=GuiInputBackendProbeKind.UINPUT_DEVICE,
        python_imports=("defusedxml", "fcntl", "screph_input.input_devices.uinput_protocol"),
        runtime_resources=(_MOUSE_TRACK_RESOURCE,),
        setup_resources=(),
        dependency_repair_hint="Provide the Screph Input Emulation Library and Linux kernel uinput support.",
        device_repair_hint="Run screph_input/linux_access/install_uinput_access.sh once with sudo; nothing is installed automatically.",
        platforms=("linux",),
    ),
    *(GuiInputBackendProfile(
        backend_id=backend_id,
        title=title,
        probe_kind=GuiInputBackendProbeKind.NATIVE_DRIVER_DEVICE,
        python_imports=(*_COMMON_IMPORTS,
                        "screph_input.input_devices.native_driver"),
        runtime_resources=(_MOUSE_TRACK_RESOURCE,),
        setup_resources=(),
        dependency_repair_hint="Provide the Screph Input Emulation Library, pywin32 and defusedxml.",
        device_repair_hint=(
            "Build, sign and qualify the selected experimental driver on a test machine. "
            "PS/2 requires both existing i8042prt device stacks; no installation is automatic."
        ),
        platforms=("win32",),
    ) for backend_id, title in (
        (GUI_INPUT_BACKEND_VHF, "Screph VHF (experimental)"),
        (GUI_INPUT_BACKEND_PS2_FILTER, "Screph PS/2 filter (experimental)"),
    )),
)

GUI_INPUT_BACKEND_PROFILES: tuple[GuiInputBackendProfile, ...] = _PROFILES
GUI_INPUT_BACKEND_PROFILE_BY_ID: Mapping[str, GuiInputBackendProfile] = (
    MappingProxyType({profile.backend_id: profile for profile in _PROFILES})
)
GUI_INPUT_BACKEND_IDS = frozenset(GUI_INPUT_BACKEND_PROFILE_BY_ID)


def get_gui_input_backend_profile(backend_id: str, *, platform_name: str | None = None) -> GuiInputBackendProfile:
    """Return an exact supported profile; unknown backends fail closed."""

    normalized = str(backend_id or "").strip().lower()
    try:
        profile = GUI_INPUT_BACKEND_PROFILE_BY_ID[normalized]
    except KeyError as exc:
        raise KeyError(f"Unsupported GUI input backend: {normalized!r}") from exc
    target = platform_name or sys.platform
    if target.startswith("linux") and normalized in {"hid", "serial"}:
        native_imports = ("fcntl", "termios") if normalized == "serial" else ()
        return replace(
            profile,
            python_imports=tuple(name for name in profile.python_imports if not name.startswith("win32")) + native_imports,
            # The shipped flasher and its configuration belong to Windows setup.
            # Linux firmware installation is an explicit external preparation.
            setup_resources=(),
            dependency_repair_hint=(
                "Provide defusedxml, hidapi and the Screph Input Emulation Library for Linux Arduino HID."
                if normalized == "hid" else
                "Provide defusedxml and the Screph Input Emulation Library; Linux serial uses termios/fcntl."
            ),
        )
    return profile


def gui_input_backend_supported(backend_id: str, *, platform_name: str | None = None) -> bool:
    target = platform_name or sys.platform
    current = "linux" if target.startswith("linux") else target
    return current in get_gui_input_backend_profile(backend_id, platform_name=target).platforms


__all__ = [
    "GUI_INPUT_BACKEND_FAKER_INPUT",
    "GUI_INPUT_BACKEND_HID",
    "GUI_INPUT_BACKEND_IDS",
    "GUI_INPUT_BACKEND_PROFILE_BY_ID",
    "GUI_INPUT_BACKEND_PROFILES",
    "GUI_INPUT_BACKEND_SERIAL",
    "GUI_INPUT_BACKEND_UINPUT",
    "GUI_INPUT_BACKEND_VHF",
    "GUI_INPUT_BACKEND_PS2_FILTER",
    "GuiInputBackendProbeKind",
    "GuiInputBackendProfile",
    "get_gui_input_backend_profile",
    "gui_input_backend_supported",
]
