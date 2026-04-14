"""Helpers for loading protected runtime packages in packaged builds."""

from __future__ import annotations

import sys
from pathlib import Path


def _contains_protected_payload(directory: Path) -> bool:
    if not directory.exists() or not directory.is_dir():
        return False
    return any(directory.glob("auth_core*.pyd")) or any(directory.glob("auth_core*.so"))


def configure_protected_runtime(base_dir: str | Path | None = None) -> list[str]:
    """Prepend packaged protected-runtime directories to ``sys.path``.

    In source/dev mode the protected directory is normally absent, so this
    function becomes a no-op and imports continue to resolve from the source
    tree. In packaged mode, it allows thin wrapper modules to resolve the
    separately compiled ``auth_core`` package before import time.
    """

    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parents[1]
    candidates = (
        root / "protected",
        root / "runtime" / "protected",
    )
    added: list[str] = []
    for candidate in candidates:
        if not _contains_protected_payload(candidate):
            continue
        resolved = str(candidate.resolve())
        if resolved in sys.path:
            continue
        sys.path.insert(0, resolved)
        added.append(resolved)
    return added
