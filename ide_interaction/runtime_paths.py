from __future__ import annotations

from pathlib import Path

from utils.app_paths import get_runtime_file


def get_window_commander_log_dir() -> Path:
    return get_runtime_file("ide_interaction", "window_commander", "logs")


def get_window_commander_config_file() -> Path:
    return get_runtime_file("ide_interaction", "window_commander", "window_config.json")


def get_trae_log_dir() -> Path:
    return get_runtime_file("ide_interaction", "trae", "logs")


def get_trae_config_file() -> Path:
    return get_runtime_file("ide_interaction", "trae", "window_config.json")
