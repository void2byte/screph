"""Operation log helpers for runtime dependency installs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from utils.app_paths import get_runtime_file


def new_runtime_dependency_log_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return get_runtime_file("logs", f"installer-runtime-{stamp}.log")


class RuntimeDependencyInstallLog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or new_runtime_dependency_log_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, message: str) -> None:
        text = str(message or "")
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(text.rstrip() + "\n")
