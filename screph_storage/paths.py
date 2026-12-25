"""Where the storage library keeps the machine's settings.

The settings belong to the machine, not to one Screph data folder: Screph run from a source checkout
keeps its data in ``<checkout>/ScrephData`` while an installed Screph and application programs use
``%LOCALAPPDATA%/Screph/ScrephData``, and all of them must clean by one policy and see each other's
timelines. The folder is ``SCREPH_CONFIG_DIR`` when set, else the platform default. Every Screph
data folder that can cite project files is listed in the settings (``data_dirs``); Screph adds its own
when the settings page opens. Per-project state (trash, receipts, lock, reference cache) lives in the
project, in the ``state_dir`` its declaration names.
"""

from __future__ import annotations

import os
from pathlib import Path

LIBRARY_DATA_PARTS = ("screph_storage",)


def data_dir() -> Path:
    override = os.environ.get("SCREPH_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip() or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Screph" / "ScrephData"
    data_home = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data_home.is_absolute():
        data_home = Path.home() / ".local" / "share"
    return data_home / "screph"


def settings_file_path() -> Path:
    """The machine's storage settings: policy, automatic cleanup, projects, Screph data folders."""
    return data_dir().joinpath(*LIBRARY_DATA_PARTS, "settings.json")


def projects_dir() -> Path:
    return data_dir() / "projects"
