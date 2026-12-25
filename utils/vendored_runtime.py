"""Helpers for enabling vendored third-party runtime packages in packaged builds."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from utils.dll_directories import add_persistent_dll_directories


_PYWIN32_DLL_HANDLES: list[object] = []
_PYWIN32_DLL_PATHS: set[str] = set()


def _iter_runtime_roots(root: Path) -> tuple[Path, ...]:
    return (
        root,
        root / "site-packages",
        root / "runtime",
        root / "runtime" / "site-packages",
    )


def _preload_pywin32_helper_dlls(pywin32_system32_dir: Path) -> list[str]:
    if sys.platform != "win32":
        return []

    load_library = getattr(ctypes, "WinDLL", None)
    if load_library is None:
        return []

    version_suffix = f"{sys.version_info.major}{sys.version_info.minor}"
    loaded: list[str] = []
    for dll_stem in ("pywintypes", "pythoncom"):
        dll_path = pywin32_system32_dir / f"{dll_stem}{version_suffix}.dll"
        if not dll_path.exists() or not dll_path.is_file():
            continue

        resolved = str(dll_path.resolve())
        if resolved in _PYWIN32_DLL_PATHS:
            continue

        try:
            handle = load_library(resolved)
        except OSError:
            continue

        _PYWIN32_DLL_HANDLES.append(handle)
        _PYWIN32_DLL_PATHS.add(resolved)
        loaded.append(resolved)

    return loaded


def configure_vendored_runtime(base_dir: str | Path | None = None) -> list[str]:
    """Expose vendored runtime packages and pywin32 helpers to the process.

    Most copied runtime packages live directly beside the bundled executable,
    which already works for normal package imports. The additional bootstrap
    here primarily covers pywin32-style layouts that expect helper paths such as
    ``win32/lib`` or ``pywin32_system32`` to be present on ``sys.path``/PATH.
    """

    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parents[1]
    added: list[str] = []

    pywin32_candidates: list[Path] = []
    for runtime_root in _iter_runtime_roots(root):
        pywin32_candidates.extend(
            (
                runtime_root / "win32",
                runtime_root / "win32" / "lib",
                runtime_root / "pythonwin",
                runtime_root / "pywin32_system32",
            )
        )

    for candidate in pywin32_candidates:
        if not candidate.exists() or not candidate.is_dir():
            continue
        resolved = str(candidate.resolve())
        if resolved not in sys.path:
            sys.path.insert(0, resolved)
            added.append(resolved)

        if candidate.name != "pywin32_system32":
            continue

        current_path = os.environ.get("PATH", "")
        path_parts = current_path.split(os.pathsep) if current_path else []
        if resolved not in path_parts:
            os.environ["PATH"] = resolved + (os.pathsep + current_path if current_path else "")
        add_persistent_dll_directories(resolved)
        _preload_pywin32_helper_dlls(candidate)

    return added
