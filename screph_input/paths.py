"""Where the input library keeps its settings, personal tracks and bundled resources.

The data directory holds user state (settings file, personal mouse tracks,
track cache). It is resolved in this order: a resolver installed by the host
program, the ``SCREPH_CONFIG_DIR``
environment variable, then the platform default. Bundled resources (firmware,
driver packages, the default mouse-track set) live inside this package.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path
from typing import Callable

LIBRARY_DATA_PARTS = ("screph_input",)
# Used by settings and personal tracks while the corresponding new path is absent.
LEGACY_DATA_PARTS = ("automation_runtime", "manager_gui", "gui_automation", "InputEmulationLibrary")

_data_dir_resolver: Callable[[], Path] | None = None


def set_data_dir_resolver(resolver: Callable[[], Path] | None) -> None:
    """Let the host program choose the input library data directory."""
    global _data_dir_resolver
    _data_dir_resolver = resolver


def data_dir() -> Path:
    if _data_dir_resolver is not None:
        return Path(_data_dir_resolver())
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


def runtime_file(*relative_parts: str) -> Path:
    """A library-owned file inside the data directory."""
    return data_dir().joinpath(*LIBRARY_DATA_PARTS, *relative_parts)


def legacy_runtime_file(*relative_parts: str) -> Path:
    return data_dir().joinpath(*LEGACY_DATA_PARTS, *relative_parts)


@cache
def resource_dir() -> Path:
    """Bundled paths share one package root. The host's data directory stays dynamic."""
    return Path(__file__).resolve().parent


def resource_file(*relative_parts: str) -> Path:
    return resource_dir().joinpath(*relative_parts)
