"""Finite native driver endpoints and passive visibility checks."""

import ctypes
import sys
from ctypes import wintypes
from types import MappingProxyType

from .driver_transport import BackendError, DriverTransport, Ps2FilterTransportPair


DRIVER_DEVICE_PATHS = MappingProxyType({
    "vhf": (r"\\.\ScrephVhfInput",),
    "ps2_filter": (Ps2FilterTransportPair.KEYBOARD_DEVICE_PATH, Ps2FilterTransportPair.MOUSE_DEVICE_PATH),
})


def create_driver_transport(backend_id: str):
    if backend_id == "vhf":
        return DriverTransport(DRIVER_DEVICE_PATHS[backend_id][0])
    if backend_id == "ps2_filter":
        return Ps2FilterTransportPair()
    raise BackendError(f"Unknown native input backend: {backend_id!r}")


def probe_driver_device_paths(backend_id: str, *, kernel32=None) -> tuple[bool, str]:
    """Query symbolic links only; no CreateFile, PING, driver setup or input."""
    try:
        paths = DRIVER_DEVICE_PATHS[backend_id]
    except KeyError as error:
        raise BackendError(f"Unknown native input backend: {backend_id!r}") from error
    if kernel32 is None:
        if sys.platform != "win32":
            return False, "Native input drivers require Windows"
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.QueryDosDeviceW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        kernel32.QueryDosDeviceW.restype = wintypes.DWORD
    for path in paths:
        target = ctypes.create_unicode_buffer(32768)
        if not kernel32.QueryDosDeviceW(path[4:], target, len(target)):
            return False, f"Native input control device is unavailable: {path}"
    return True, "Native driver endpoints are visible; execution still requires the protocol handshake"
