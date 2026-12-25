from __future__ import annotations

import importlib
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from utils.app_paths import get_runtime_file


@dataclass(frozen=True)
class OpenHandsRuntimePaths:
    workspace_root: Path
    runtime_root: Path
    profile_root: Path
    staging_root: Path


def codegen_temp_root() -> Path:
    temp_root = get_runtime_file("runtime", "codegen")
    temp_root.mkdir(parents=True, exist_ok=True)
    return temp_root


def build_openhands_runtime_paths(
    *,
    workspace_root: Path,
    runtime_tag: str = "default",
) -> OpenHandsRuntimePaths:
    temp_root = codegen_temp_root()
    runtime_root = temp_root / f"openhands_runtime_{runtime_tag}"
    profile_root = runtime_root / "profiles"
    staging_root = Path(workspace_root) / ".screph_openhands" / "staged"
    runtime_root.mkdir(parents=True, exist_ok=True)
    profile_root.mkdir(parents=True, exist_ok=True)
    staging_root.mkdir(parents=True, exist_ok=True)
    return OpenHandsRuntimePaths(
        workspace_root=Path(workspace_root),
        runtime_root=runtime_root,
        profile_root=profile_root,
        staging_root=staging_root,
    )


@contextmanager
def apply_openhands_runtime_environment(
    paths: OpenHandsRuntimePaths,
) -> Iterator[OpenHandsRuntimePaths]:
    os.environ.setdefault("OPENHANDS_SUPPRESS_BANNER", "1")
    previous_profile_root = None
    profile_store_module = None
    try:
        profile_store_module = importlib.import_module(
            "openhands.sdk.llm.llm_profile_store"
        )
    except Exception:
        profile_store_module = None
    else:
        previous_profile_root = getattr(
            profile_store_module,
            "_DEFAULT_PROFILE_DIR",
            None,
        )
        profile_store_module._DEFAULT_PROFILE_DIR = paths.profile_root

    try:
        yield paths
    finally:
        if profile_store_module is not None and previous_profile_root is not None:
            profile_store_module._DEFAULT_PROFILE_DIR = previous_profile_root
