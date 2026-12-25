"""Bounded Python thread locations for the current managed test process only."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import threading
from uuid import uuid4

from .contracts import utc_now


MAX_THREADS = 64
MAX_FRAMES = 24
MAX_BYTES = 131_072


def capture_thread_snapshot():
    """Read frame metadata, never locals, source lines, or another process."""
    frames = sys._current_frames()
    try:
        threads = {thread.ident: thread for thread in threading.enumerate()}
        rows = []
        for ident, frame in sorted(frames.items())[:MAX_THREADS]:
            thread = threads.get(ident)
            locations = []
            try:
                while frame is not None and len(locations) < MAX_FRAMES:
                    code = frame.f_code
                    locations.append({"file": Path(code.co_filename).name[:160],
                                      "function": code.co_name[:160], "line": frame.f_lineno})
                    frame = frame.f_back
                rows.append({"thread_id": ident,
                             "name": thread.name[:100] if thread is not None else "",
                             "daemon": thread.daemon if thread is not None else None,
                             "frames": locations, "frames_truncated": frame is not None})
            finally:
                del frame
        return {"format": "screph.test-thread-snapshot.v1", "pid": os.getpid(),
                "created_at": utc_now(), "thread_count": len(frames),
                "threads_truncated": len(frames) > MAX_THREADS, "threads": rows,
                "locals_included": False, "source_lines_included": False}
    finally:
        frames.clear()


def write_thread_snapshot(workspace_root):
    directory = Path(workspace_root) / "test-diagnostics"
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or getattr(directory, "is_junction", lambda: False)():
        raise ValueError("Thread diagnostics require the owned workspace directory")
    if sum(1 for _ in directory.glob("thread-snapshot-*.json")) >= 32:
        raise ValueError("This test session has reached its thread snapshot limit")
    snapshot = capture_thread_snapshot()
    data = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
    while len(data) > MAX_BYTES:
        shortened = False
        for row in snapshot["threads"]:
            if len(row["frames"]) > 1:
                row["frames"].pop()
                row["frames_truncated"] = True
                shortened = True
        if not shortened:
            raise ValueError("Thread diagnostic metadata exceeded its size limit")
        data = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
    path = directory / ("thread-snapshot-" + uuid4().hex + ".json")
    with path.open("xb") as stream:
        stream.write(data)
    return {"captured": True, "path": str(path), "sha256": sha256(data).hexdigest(),
            "pid": snapshot["pid"], "thread_count": snapshot["thread_count"]}
