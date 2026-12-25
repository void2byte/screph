"""One OS-held authority for the active Selector format's save and recovery."""

from pathlib import Path

from project_core.locking import AdvisoryFileLock
from .project_location import read_project_object, safe_project_path
from .result_project_adapter import result_project_lock, SOURCE_PROJECT_MARKER


def current_project_lock(filepath: str | Path) -> AdvisoryFileLock:
    path = safe_project_path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    root = path.parent
    marker = root / SOURCE_PROJECT_MARKER
    if marker.exists():
        payload = read_project_object(marker)
        if (
            payload.get("role") != "canonical_source_project"
            or payload.get("project_file") != path.name
        ):
            raise ValueError("Source marker does not identify the project being saved")
        root = root.parent
    return result_project_lock(root)
