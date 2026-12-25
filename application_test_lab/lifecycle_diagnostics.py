"""Observe managed shutdown phases without changing application teardown."""
import faulthandler
from pathlib import Path

from .contracts import utc_now
from .thread_snapshot import write_thread_snapshot
from .verification_log import bounded_json

# Shorter than client.SHUTDOWN_GRACE_MS, after which the process is terminated.
STALL_DUMP_S = 20
_stall_file = None


def dump_stacks_of_a_stalled_shutdown(workspace_root):
    """Write the stacks of every thread to ``test-diagnostics/shutdown-stall.txt`` when the
    process is still alive shortly before the client terminates it."""
    global _stall_file
    try:
        path = Path(workspace_root) / "test-diagnostics" / "shutdown-stall.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        _stall_file = path.open("w", encoding="utf-8")  # faulthandler writes to its descriptor later
        faulthandler.dump_traceback_later(STALL_DUMP_S, file=_stall_file)
    except (OSError, RuntimeError, ValueError):
        pass


def record_test_lifecycle(workspace_root, phase, *, application=None, snapshot=False, **fields):
    payload = dict(event="native_lifecycle", phase=phase, time=utc_now(), **fields)
    try:
        if snapshot:
            payload["thread_snapshot"] = write_thread_snapshot(workspace_root)
            barrier = getattr(getattr(application, "app", None), "_application_shutdown_barrier", None)
            if barrier is not None:
                payload["shutdown_barrier"] = barrier.snapshot()
    except Exception as error:
        payload["diagnostic_error"] = str(error)[:240]
    try:
        print("[demo-check] " + bounded_json(payload), flush=True)
    except OSError:
        # Observation must not turn a closed diagnostic pipe into an app error.
        pass
