"""Virtual input devices as the X server sees them: acceptance and pointer scale.

Creating a uinput device only makes the kernel announce it. Events reach the
desktop after the X server has opened the device, which depends on its
configuration and its installed input driver, so acceptance is observed here.
"""

from __future__ import annotations

import logging
import struct
import time

from screph_process.linux_x11 import INTEGER, X11RequestError

from .errors import InputCancelled, InputEmulationError

KEYBOARD_NAME = "Screph virtual keyboard"
MOUSE_NAME = "Screph virtual mouse"
OWN_NAMES = KEYBOARD_NAME, MOUSE_NAME
_POLL_SECONDS = 0.05
_LIBINPUT_PROFILE, _LIBINPUT_SPEED = "libinput Accel Profile Enabled", "libinput Accel Speed"
_SERVER_PROFILE = "Device Accel Profile"

logger = logging.getLogger("InputEmulation")


def attached_devices(x11) -> dict[int, str]:
    """Names of the enabled keyboards and pointers that drive the desktop, by X device number."""
    reply = x11.request(x11.extension("XInputExtension"), struct.pack("<HH", 0, 0), data=48)  # XIQueryDevice
    count, = struct.unpack_from("<H", reply, 8)
    offset, devices = 32, {}
    for _ in range(count):
        number, kind, _master, classes, name_length, enabled = struct.unpack_from("<HHHHHB", reply, offset)
        offset += 12
        name = reply[offset:offset + name_length].decode("utf-8", "replace")
        offset += (name_length + 3) // 4 * 4
        for _ in range(classes):
            length, = struct.unpack_from("<H", reply, offset + 2)
            offset += 4 * length
        if enabled and kind in (3, 4):  # attached slave pointer, attached slave keyboard
            devices[number] = name
    return devices


def own_devices(x11) -> dict[int, str]:
    return {number: name for number, name in attached_devices(x11).items() if name in OWN_NAMES}


def _property(x11, device: int, name: str):
    """(format, value bytes) of a device property, or None."""
    reply = x11.request(x11.extension("XInputExtension"),
                        struct.pack("<HBBIIII", device, 0, 0, x11.atom(name), 0, 0, 1024), data=59)  # XIGetProperty
    kind, _remaining, count, width = struct.unpack_from("<IIIB", reply, 8)
    return (width, reply[32:32 + count * width // 8]) if kind else None


def _set_property(x11, device: int, name: str, kind: int, width: int, value: bytes) -> None:
    x11.request(x11.extension("XInputExtension"),
                struct.pack("<HBBIII", device, 0, width, x11.atom(name), kind, len(value) * 8 // width) + value,
                data=57, reply=False)  # XIChangeProperty


def find_devices(x11, nodes: dict[str, str]) -> dict[str, int]:
    """X device numbers of our kernel devices, matched by event node rather than by name."""
    wanted, found = {node: role for role, node in nodes.items()}, {}
    for number in own_devices(x11):
        try:
            value = _property(x11, number, "Device Node")
        except X11RequestError:
            continue  # The device left between the two requests.
        role = wanted.get(value[1].rstrip(b"\0").decode("utf-8", "replace")) if value else None
        if role is not None:
            found[role] = number
    return found


def wait_for_acceptance(x11, nodes: dict[str, str], *, timeout: float, cancel_event=None) -> dict[str, int]:
    deadline = time.monotonic() + timeout
    while True:
        found = find_devices(x11, nodes)
        if len(found) == len(nodes):
            return found
        if time.monotonic() >= deadline:
            missing = ", ".join(sorted(set(nodes) - set(found)))
            raise InputEmulationError(
                f"The X server did not accept the virtual {missing} within {timeout:g} s. It needs a libinput or "
                "evdev driver (Debian/Ubuntu package xserver-xorg-input-libinput) that was installed before the "
                "server started, and AutoAddDevices left enabled; restart the desktop session after installing it")
        if cancel_event is None:
            time.sleep(_POLL_SECONDS)
        elif cancel_event.wait(_POLL_SECONDS):
            raise InputCancelled("Waiting for the virtual input devices was cancelled")


def disable_pointer_acceleration(x11, device: int) -> bool:
    """One count moves our own pointer by one pixel; other mice keep the user's settings."""
    profile = _property(x11, device, _LIBINPUT_PROFILE)
    if profile is not None:
        # Adaptive, flat and (newer servers) custom; exactly one is enabled.
        flat = bytes([0, 1, 0][:len(profile[1])])
        if profile[1] != flat:
            _set_property(x11, device, _LIBINPUT_PROFILE, INTEGER, 8, flat)
        speed = _property(x11, device, _LIBINPUT_SPEED)
        if speed is not None and struct.unpack("<f", speed[1][:4])[0] != 0.0:
            _set_property(x11, device, _LIBINPUT_SPEED, x11.atom("FLOAT"), 32, struct.pack("<f", 0.0))
        return True
    profile = _property(x11, device, _SERVER_PROFILE)
    if profile is not None:
        if struct.unpack("<i", profile[1][:4])[0] != -1:
            _set_property(x11, device, _SERVER_PROFILE, INTEGER, 32, struct.pack("<i", -1))
        return True
    # Movement is still checked point by point against the observed cursor.
    logger.warning("The X driver of %s has no acceleration property; its pointer scale is unknown", MOUSE_NAME)
    return False
