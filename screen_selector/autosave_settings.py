"""Selector autosave destination validation without creating files or folders."""

import os
from pathlib import Path

from project_core.paths import ProjectPathService
from utils.app_paths import get_runtime_file


def default_selector_autosave_path() -> str:
    return os.fspath(ProjectPathService(get_runtime_file()).autosave_root)


def selector_autosave_path(settings_manager) -> str:
    """Capture the destination once when creating the Selector window."""
    return settings_manager.get_setting(
        "ui.auto_save_path", default_selector_autosave_path(), expected_type=str,
    )


def autosave_path_issue(value: str, *, check_access: bool = True) -> str:
    if not value or not value.strip():
        return "empty"
    if any(ord(char) < 32 for char in value):
        return "invalid"
    path = Path(value)
    if not path.is_absolute():
        return "relative"
    if os.name == "nt" and any(
        any(char in '<>:"|?*' for char in part) or part.endswith((".", " "))
        or part.split(".", 1)[0].upper() in {
            "CON", "PRN", "AUX", "NUL",
            *(f"COM{number}" for number in range(1, 10)),
            *(f"LPT{number}" for number in range(1, 10)),
        }
        for part in path.parts[1:]
    ):
        return "invalid"
    if not check_access:
        return ""
    try:
        # New folders are allowed, but their nearest existing parent must be
        # a writable directory. Validation itself never creates that folder.
        parent = path
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if not parent.is_dir():
            return "not_directory"
        if not os.access(parent, os.W_OK):
            return "not_writable"
    except (OSError, ValueError):
        return "unavailable"
    return ""


def valid_autosave_path(value: str) -> bool:
    # Typed reads must be cheap and independent of temporary volume access.
    # The dialog checks availability at Apply; the actual writer owns I/O errors.
    return not autosave_path_issue(value, check_access=False)
