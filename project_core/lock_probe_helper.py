"""Minimal child-process helper for project-writer-lock capability probes."""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Sequence

from .locking import LockUnavailableError, ProjectLockMetadata, ProjectWriterLock

LOCK_PROBE_ACQUIRED_EXIT_CODE = 0
LOCK_PROBE_UNAVAILABLE_EXIT_CODE = 23
LOCK_PROBE_ERROR_EXIT_CODE = 24


def main(argv: Sequence[str] | None = None) -> int:
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 1:
        print("project lock probe requires one absolute project root", file=sys.stderr)
        return LOCK_PROBE_ERROR_EXIT_CODE
    root = Path(arguments[0])
    metadata = ProjectLockMetadata(
        project_id="project:filesystem-probe-child",
        pid=os.getpid(),
        process_started_at="2026-08-23T00:00:00Z",
        nonce="filesystem-probe-child",
        app_version="filesystem-probe-v1",
    )
    try:
        with ProjectWriterLock(root, metadata):
            pass
    except LockUnavailableError:
        return LOCK_PROBE_UNAVAILABLE_EXIT_CODE
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return LOCK_PROBE_ERROR_EXIT_CODE
    return LOCK_PROBE_ACQUIRED_EXIT_CODE


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "LOCK_PROBE_ACQUIRED_EXIT_CODE",
    "LOCK_PROBE_ERROR_EXIT_CODE",
    "LOCK_PROBE_UNAVAILABLE_EXIT_CODE",
    "main",
]
