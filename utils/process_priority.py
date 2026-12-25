"""Scheduling priority of a process of this user: read it, set it, name it.

Windows priority classes only. A child does not inherit a class above normal,
and a virtual environment's ``python.exe`` starts the real interpreter as its
child, so a server sets its own class from inside and sets it on each worker it
starts. Elsewhere the calls report ``unsupported`` and change nothing.
"""
from __future__ import annotations

import ctypes
import sys

NORMAL, ABOVE_NORMAL, HIGH = "normal", "above_normal", "high"
PRIORITIES = (NORMAL, ABOVE_NORMAL, HIGH)
UNSUPPORTED = "unsupported"
_CLASSES = {"idle": 0x40, "below_normal": 0x4000, NORMAL: 0x20, ABOVE_NORMAL: 0x8000, HIGH: 0x80,
            "realtime": 0x100}
_NAMES = {value: name for name, value in _CLASSES.items()}
_QUERY_LIMITED, _SET_INFORMATION = 0x1000, 0x0200


def _kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.GetPriorityClass.argtypes = (ctypes.c_void_p,)
    kernel.GetPriorityClass.restype = ctypes.c_uint32
    kernel.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    return kernel


def process_priority(pid: int | None = None) -> str:
    """The priority class name of ``pid`` (default: this process), or ``unsupported`` / ``unknown``."""
    if sys.platform != "win32":
        return UNSUPPORTED
    kernel = _kernel()
    handle = kernel.GetCurrentProcess() if pid is None else kernel.OpenProcess(_QUERY_LIMITED, 0, int(pid))
    if not handle:
        return "unknown"
    try:
        return _NAMES.get(kernel.GetPriorityClass(handle), "unknown")
    finally:
        if pid is not None:
            kernel.CloseHandle(handle)


def set_process_priority(name: str, pid: int | None = None) -> bool:
    """Give ``pid`` (default: this process) the class ``name``; False when the system refused or cannot."""
    if name not in PRIORITIES:
        raise ValueError("Process priority must be one of: " + ", ".join(PRIORITIES))
    if sys.platform != "win32":
        return False
    kernel = _kernel()
    handle = (kernel.GetCurrentProcess() if pid is None
              else kernel.OpenProcess(_SET_INFORMATION | _QUERY_LIMITED, 0, int(pid)))
    if not handle:
        return False
    try:
        return bool(kernel.SetPriorityClass(handle, _CLASSES[name]))
    finally:
        if pid is not None:
            kernel.CloseHandle(handle)
