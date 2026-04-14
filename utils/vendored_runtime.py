"""Helpers for enabling vendored third-party runtime packages in packaged builds."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from utils.dll_directories import add_persistent_dll_directories


def _iter_runtime_roots(root: Path) -> tuple[Path, ...]:
    return (
        root,
        root / "site-packages",
        root / "runtime",
        root / "runtime" / "site-packages",
    )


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

    return added
