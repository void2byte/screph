"""Canonical path helpers for Vosk speech models."""

from __future__ import annotations

import os
from pathlib import Path

from utils.app_paths import get_runtime_file, resolve_runtime_path


def get_vosk_models_dir() -> Path:
    """Return the canonical directory for Vosk and recasepunc models."""
    return get_runtime_file("model")


def resolve_vosk_model_path(model_path: str | os.PathLike[str] | None) -> str:
    """Resolve a Vosk model path against the canonical runtime model directory."""
    if model_path is None:
        return ""

    raw_text = os.fspath(model_path).strip()
    if not raw_text:
        return ""

    expanded = Path(os.path.expandvars(raw_text)).expanduser()
    return os.fspath(resolve_runtime_path(expanded, "model"))
