"""Resolve the application location and environment for Learning workers."""

from __future__ import annotations

import os
from pathlib import Path

from utils.runtime_detection import is_packaged_runtime


def worker_process_environment() -> tuple[Path, dict[str, str]]:
    """Keep worker imports independent of the calling workflow's location."""
    application_root = Path(__file__).resolve().parents[1]
    environment = os.environ.copy()
    environment["PYTHONUNBUFFERED"] = "1"
    if is_packaged_runtime():
        environment.pop("PYTHONPATH", None)
    else:
        environment["PYTHONPATH"] = str(application_root)
    return application_root, environment
