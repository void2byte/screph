"""Small, diagnostics-safe platform descriptions."""

from __future__ import annotations

import platform
import sys


def platform_description() -> str:
    """Return a useful platform description without using WMI on Windows."""

    if sys.platform != "win32":
        return platform.platform()

    version = sys.getwindowsversion()
    release = f"{version.major}.{version.minor}.{version.build}"
    service_pack = str(version.service_pack or "").strip()
    return "-".join(part for part in ("Windows", release, service_pack) if part)
