"""Confirm a live Windows process chain by PID and creation time. No command lines or arguments."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os

from .windows_process_identity import process_context


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
        ("image", wintypes.WCHAR * 260),
    ]


def _parents():
    """Only keep the two identifiers from each Toolhelp entry, for this check alone."""
    if os.name != "nt":
        raise OSError("Windows process identity required")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = (wintypes.DWORD, wintypes.DWORD), wintypes.HANDLE
    first, following = kernel.Process32FirstW, kernel.Process32NextW
    for call in (first, following):
        call.argtypes, call.restype = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)), wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        result = {}
        ok = first(handle, ctypes.byref(entry))
        while ok:
            result[entry.pid] = entry.parent
            ok = following(handle, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(ctypes.get_last_error())
        return result
    finally:
        if not kernel.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


def live_lineage(child, root):
    """Return a live, same-user chain up to the exact root, or None if custody is uncertain."""
    local = process_context()
    parents = _parents()
    chain = []
    pid = child["pid"]
    seen = set()
    while pid and pid not in seen:
        seen.add(pid)
        actual = process_context(pid)
        if (not actual or not actual["running"] or actual["user_sid"] != local["user_sid"]
                or actual["session_id"] != local["session_id"]):
            return None
        birth = actual["created_at"]
        if (not chain and birth != child["created_at"]) or (chain and birth >= chain[-1][1]):
            return None
        chain.append((pid, birth))
        if pid == root["pid"]:
            if birth != root["created_at"]:
                return None
            return tuple(chain)
        pid = parents.get(pid)
    return None
