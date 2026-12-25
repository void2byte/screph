"""Read Windows filesystem prerequisites and locate the one repair helper.

Observation never elevates or changes the machine. The shared PowerShell helper
is also used by post-clone setup, before Python dependencies are installed.
"""

from __future__ import annotations

import ctypes
import sys
from enum import Enum
from pathlib import Path

from utils.app_paths import get_resource_file


class LongPathsStatus(Enum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"

    @property
    def ready(self) -> bool:
        return self in (self.ENABLED, self.NOT_APPLICABLE)


def read_long_paths_status() -> LongPathsStatus:
    if sys.platform != "win32":
        return LongPathsStatus.NOT_APPLICABLE
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\FileSystem",
            access=winreg.KEY_READ,
        ) as key:
            value, kind = winreg.QueryValueEx(key, "LongPathsEnabled")
        if kind == winreg.REG_DWORD and value == 1:
            return LongPathsStatus.ENABLED
        return LongPathsStatus.DISABLED
    except FileNotFoundError:
        return LongPathsStatus.DISABLED
    except OSError:
        return LongPathsStatus.UNAVAILABLE


def _windows_system_directory() -> Path:
    # Do not resolve executable names through PATH or the working directory.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_directory = kernel32.GetSystemDirectoryW
    get_directory.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    get_directory.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_directory(buffer, len(buffer))
    if not length or length >= len(buffer):
        raise OSError("Cannot resolve the Windows system directory")
    return Path(buffer.value)


def long_paths_enable_command() -> tuple[str, list[str]]:
    """Return a normal-user command; the helper elevates only fixed reg.exe args."""
    if sys.platform != "win32":
        raise OSError("Windows long paths are not applicable to this platform")
    executable = _windows_system_directory() / "WindowsPowerShell/v1.0/powershell.exe"
    helper = get_resource_file("runtime", "filesystem", "enable_long_paths.ps1")
    if not executable.is_file() or not helper.is_file():
        raise FileNotFoundError("The Windows long paths setup helper is missing")
    return str(executable), [
        "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
        "-ExecutionPolicy", "Bypass", "-File", str(helper),
    ]
