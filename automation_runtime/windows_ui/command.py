"""Resolve the fixed helper from the Windows system directory, never PATH."""
from __future__ import annotations

import base64
import ctypes
from pathlib import Path
import sys

from .observation_script import UIA_OBSERVER_SCRIPT


def windows_ui_command(script: str = UIA_OBSERVER_SCRIPT) -> tuple[str, list[str]]:
    if sys.platform != "win32":
        raise OSError("windows_only")
    get_directory = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemDirectoryW
    get_directory.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    get_directory.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_directory(buffer, len(buffer))
    if not length or length >= len(buffer):
        raise OSError("system_directory_unavailable")
    executable = Path(buffer.value) / "WindowsPowerShell/v1.0/powershell.exe"
    if not executable.is_file():
        raise OSError("system_powershell_unavailable")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return str(executable), [
        "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
        "-MTA", "-EncodedCommand", encoded,
    ]
