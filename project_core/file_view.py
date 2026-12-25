"""Neutral read port for a project whose files may use different locations.

The delivery owner supplies the mapping. Runtime consumers must not fall back
to an adjacent original file when a declared reference cannot be resolved.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

from .paths import validate_artifact_ref, validate_project_artifact_root
from .storage import ArtifactStore


class ProjectFileView(Protocol):
    @property
    def canonical_path(self) -> Path: ...

    def resolve_project_ref(self, ref: str) -> Path: ...


def require_view_project(path: str | Path, view: ProjectFileView | None) -> None:
    """Reject a view supplied for another canonical document, without resolving links."""
    if view is None:
        return
    actual = Path(view.canonical_path)
    if (not actual.is_absolute()
            or os.path.normcase(os.path.abspath(path)) != os.path.normcase(str(actual))):
        raise ValueError("project_file_view_canonical_mismatch")


class ProjectViewArtifactReader:
    """The small ArtifactStore read interface used by saved CV references."""

    def __init__(self, view: ProjectFileView, artifact_root: str):
        self._view = view
        self._artifact_root = validate_project_artifact_root(artifact_root)

    def read_bytes(self, ref: str, *, max_bytes: int) -> bytes:
        relative = self._artifact_root + "/" + validate_artifact_ref(ref)
        path = Path(self._view.resolve_project_ref(relative))
        return ArtifactStore(path.parent).read_bytes(path.name, max_bytes=max_bytes)
