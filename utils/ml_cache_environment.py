"""Managed cache locations for optional ML runtimes."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from utils.app_paths import get_runtime_file


logger = logging.getLogger(__name__)


def managed_ml_cache_root() -> Path:
    return get_runtime_file("runtime", "ml_cache")


def managed_torch_home() -> Path:
    return managed_ml_cache_root() / "torch"


def _set_managed_env(name: str, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    target_text = os.fspath(target)
    current = str(os.environ.get(name) or "").strip()
    if current and Path(current).expanduser().resolve() != target.resolve():
        logger.warning(
            "Overriding external ML cache environment variable %s=%s with %s",
            name,
            current,
            target_text,
        )
    os.environ[name] = target_text


def configure_managed_ml_cache_environment() -> dict[str, str]:
    """Route ML library caches into ScrephData instead of user home folders."""

    root = managed_ml_cache_root()
    values = {
        "HF_HOME": root / "huggingface",
        "HF_HUB_CACHE": root / "huggingface" / "hub",
        "HUGGINGFACE_HUB_CACHE": root / "huggingface" / "hub",
        "TRANSFORMERS_CACHE": root / "huggingface" / "transformers",
        "TORCH_HOME": managed_torch_home(),
        "YOLO_CONFIG_DIR": root / "ultralytics",
        "ULTRALYTICS_CONFIG_DIR": root / "ultralytics",
    }
    for name, target in values.items():
        _set_managed_env(name, target)
    return {name: os.environ[name] for name in values}


__all__ = [
    "configure_managed_ml_cache_environment",
    "managed_ml_cache_root",
    "managed_torch_home",
]
