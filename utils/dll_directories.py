"""Helpers for keeping Windows DLL search directories alive for the process."""

from __future__ import annotations

import os
import sys
from pathlib import Path


_DLL_DIRECTORY_HANDLES: list[object] = []
_DLL_DIRECTORY_PATHS: set[str] = set()


def add_persistent_dll_directories(*directories: str | Path) -> list[str]:
    """Register DLL directories and retain their handles for process lifetime."""

    if sys.platform != "win32":
        return []

    add_dll_directory = getattr(os, "add_dll_directory", None)
    if add_dll_directory is None:
        return []

    added: list[str] = []
    for directory in directories:
        candidate = Path(directory)
        if not candidate.exists() or not candidate.is_dir():
            continue

        resolved = str(candidate.resolve())
        if resolved in _DLL_DIRECTORY_PATHS:
            continue

        try:
            handle = add_dll_directory(resolved)
        except OSError:
            continue

        _DLL_DIRECTORY_HANDLES.append(handle)
        _DLL_DIRECTORY_PATHS.add(resolved)
        added.append(resolved)

    return added
