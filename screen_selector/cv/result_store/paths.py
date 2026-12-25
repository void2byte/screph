from __future__ import annotations

from pathlib import Path

from utils.app_paths import get_runtime_file


def get_cv_results_dir() -> Path:
    return get_runtime_file("screen_selector", "cv", "results")


def get_cv_session_dir(session_id: str) -> Path:
    return get_cv_results_dir() / session_id


def get_recent_sessions_path() -> Path:
    return get_cv_results_dir() / "recent_sessions.json"
