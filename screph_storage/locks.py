"""OS locks between processes: the lock ends with its process, a leftover file means nothing."""

from __future__ import annotations

import os
from pathlib import Path
import time

ATTEMPTS = 10


def try_lock(path: Path):
    """An open stream that holds the lock until it is closed, or None when somebody else has it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    try:
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        return None
    return stream


def retried(action):
    """A rename on Windows fails while a scanner or a reader holds the file for a moment."""
    for left in reversed(range(ATTEMPTS)):
        try:
            return action()
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


def wait_lock(path: Path, wait_s: float):
    deadline = time.monotonic() + wait_s
    while (stream := try_lock(path)) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    return stream
