"""Memory of this computer: installed, and what the system can still promise to programs."""

import ctypes
import os
import sys


def _windows_status():
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in (
                "total", "available", "total_page", "available_page", "total_virtual",
                "available_virtual", "available_extended")]

    status = Status()
    status.length = ctypes.sizeof(status)
    return status if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None


def installed_bytes():
    if sys.platform == "win32":
        status = _windows_status()
        return int(status.total) if status else None
    try:
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (AttributeError, ValueError, OSError):
        return None


def available_bytes():
    """What programs can still allocate, the page file included. On Windows this is the commit reserve:
    an allocation fails without it even while the task manager shows free memory."""
    if sys.platform == "win32":
        status = _windows_status()
        return int(status.available_page) if status else None
    try:
        import psutil

        return int(psutil.virtual_memory().available + psutil.swap_memory().free)
    except (ImportError, OSError):
        return None
