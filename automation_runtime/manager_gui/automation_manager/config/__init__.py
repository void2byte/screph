from __future__ import annotations

import sys
from pathlib import Path

from .theme_integration import apply_theme, get_theme_mode


def get_project_root() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        return exe_dir.parent if exe_dir.name.lower() == "automation_manager" else exe_dir
    return Path(__file__).resolve().parents[4]


__all__ = ["apply_theme", "get_theme_mode", "get_project_root"]
