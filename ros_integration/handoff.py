"""Portable, project-owned ROS settings for the common immutable snapshot."""
from __future__ import annotations

from pathlib import Path

from .node_input import canonical_bytes
from .project_input import read_project_binding

PROGRAM_CONTRACT_ROLE = "ros_program_contract"
PROGRAM_CONTRACT_NAME = "ROS_PROGRAM_CONTRACT.json"


def capture_project_program_binding(canonical_path: Path, *, project_id: str) -> bytes | None:
    """Freeze validated settings under the same authority as their writer.

    Output files can still describe the previous save at this publication
    boundary. Their validity belongs to output preparation and target admission,
    so capturing authored settings never consults the derived ROS inventory.
    """
    from screen_selector.selector.persistence.current_project_lock import current_project_lock

    with current_project_lock(canonical_path):
        binding = read_project_binding(canonical_path)
        if binding is None:
            return None
        if binding["project_id"] != project_id:
            raise ValueError("ROS program settings belong to another snapshot project")
        # Serialize the already validated, detached value; do not reread an
        # independently mutable sidecar after releasing its project lock.
        return canonical_bytes(binding)
