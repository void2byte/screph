"""Read-only validation of a user-selected Industrial evidence folder."""

from __future__ import annotations

import json
from pathlib import Path

from .domain.manifests import IndustrialCvArtifactLayout, IndustrialCvSessionManifest


def inspect_industrial_store_folder(path: str | Path) -> tuple[Path, str]:
    if not str(path).strip():
        raise ValueError("Industrial evidence folder is required.")
    root = Path(path).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Industrial evidence folder must be a directory.")
    manifest_path = IndustrialCvArtifactLayout(root).manifest_path
    if manifest_path.exists():
        manifest = IndustrialCvSessionManifest.from_dict(
            json.loads(manifest_path.read_text(encoding="utf-8"))
        )
        return root, manifest.session_id
    if next(root.iterdir(), None) is not None:
        raise ValueError("Industrial evidence folder must be empty or contain an Industrial session.")
    return root, "industrial_session"
