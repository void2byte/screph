"""Agent documents: retention."""

from __future__ import annotations

from pathlib import Path

from .contracts import AgentDocumentAdapterError


def _remove_current_projection(projection_root: Path) -> None:
    current_path = projection_root / "current.json"
    if current_path.is_symlink():
        raise AgentDocumentAdapterError("refusing to remove symlinked projection path")
    current = current_path.resolve()
    expected_root = projection_root.resolve()
    if not current.is_relative_to(expected_root) or current.name != "current.json":
        raise AgentDocumentAdapterError("refusing to remove unsafe projection path")
    if not current.exists():
        return
    if not current.is_file():
        raise AgentDocumentAdapterError("projection pointer is not a regular file")
    current.unlink()


def _prune_old_generations(projection_root: Path, active_projection_id: str) -> None:
    generations = projection_root / "generations"
    if not generations.exists():
        return
    if generations.is_symlink() or not generations.is_dir():
        raise AgentDocumentAdapterError("agent document generations path is unsafe")
    import shutil

    for candidate in generations.iterdir():
        if candidate.name == active_projection_id or candidate.name.startswith(".g-"):
            continue
        if candidate.is_symlink() or not candidate.is_dir():
            raise AgentDocumentAdapterError("agent document generation is unsafe")
        shutil.rmtree(candidate)
