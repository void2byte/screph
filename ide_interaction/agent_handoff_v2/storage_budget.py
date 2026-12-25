"""Disk capacity checks for immutable Handoff publication, not payload quotas."""

from __future__ import annotations

import errno
from pathlib import Path
import shutil


def require_disk_space(directory: Path, required_bytes: int, *, stage: str) -> None:
    """Check an existing destination volume; this is not a space reservation.

    Owners retain atomic writes and cleanup for a concurrent ENOSPC. CAS callers
    check only absent objects; delivery callers count every physical copy.
    """
    if type(required_bytes) is not int or required_bytes < 0:
        raise ValueError("invalid_handoff_storage_estimate")
    available = shutil.disk_usage(directory).free
    if required_bytes > available:
        raise OSError(errno.ENOSPC, f"Insufficient disk space for {stage}: "
                      f"required_bytes={required_bytes}, available_bytes={available}")
