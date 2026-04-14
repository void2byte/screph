"""Path helpers for runtime data, bundled resources, and logs."""

from __future__ import annotations

import os
import sys
from pathlib import Path


FROZEN_RUNTIME_DIR_NAME = "ScrephData"


def get_project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def get_install_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return get_project_root()


def get_runtime_data_dir() -> Path:
    override = os.environ.get("SCREPH_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()

    if getattr(sys, "frozen", False):
        return get_install_root() / FROZEN_RUNTIME_DIR_NAME

    return get_project_root() / FROZEN_RUNTIME_DIR_NAME


def get_resource_root() -> Path:
    """Return the program root that contains bundled, updateable resources."""
    return get_install_root()


def get_runtime_file(*relative_parts: str) -> Path:
    return get_runtime_data_dir().joinpath(*relative_parts)


def get_resource_file(*relative_parts: str) -> Path:
    return get_resource_root().joinpath(*relative_parts)


def resolve_runtime_path(path_value: str | Path, *base_parts: str) -> Path:
    runtime_root = get_runtime_data_dir()
    default_root = runtime_root.joinpath(*base_parts) if base_parts else runtime_root

    if path_value is None:
        return default_root

    raw_text = os.fspath(path_value).strip()
    if not raw_text:
        return default_root

    candidate = Path(os.path.expandvars(raw_text)).expanduser()

    if candidate.is_absolute():
        return candidate

    normalized_parts = tuple(part for part in candidate.parts if part not in ("", "."))
    if normalized_parts and normalized_parts[0] == FROZEN_RUNTIME_DIR_NAME:
        normalized_parts = normalized_parts[1:]
    if base_parts and normalized_parts[: len(base_parts)] == base_parts:
        normalized_parts = normalized_parts[len(base_parts) :]
    return default_root.joinpath(*normalized_parts)


def get_default_log_file_path(filename: str = "log.txt") -> Path:
    return get_runtime_file("logs", filename)
