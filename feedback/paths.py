"""Writable per-user location for local feedback drafts."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def get_feedback_dir() -> Path:
    """Resolve a path without creating or inspecting files."""
    override = os.environ.get("SCREPH_CONFIG_DIR")
    if override:
        return Path(override) / "feedback"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "Screph" / "feedback"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "Screph" / "feedback"
