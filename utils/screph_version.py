"""Build-time version metadata for setuptools/pyproject."""

from __future__ import annotations

import json
from pathlib import Path


def _load_version() -> str:
    version_file = Path(__file__).resolve().parents[1] / "version.json"
    if version_file.exists():
        try:
            payload = json.loads(version_file.read_text(encoding="utf-8"))
            version = str(payload.get("version", "")).strip()
            if version:
                return version
        except (OSError, ValueError):
            pass
    return "0.1.0"


__version__ = _load_version()
