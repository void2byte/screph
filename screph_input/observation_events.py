"""Opt-in dispatch metadata for an independent observer, without capture/input.

The journal is best-effort diagnostics. It never authorizes input or reports a
visual postcondition, and its failures must not make an input operation retryable.
"""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import queue
import sys
import threading
import time
import uuid


ENVIRONMENT_VARIABLE = "SCREPH_INPUT_EVENT_DIR"
ACTION_NAMES = frozenset({"click", "move", "key", "hotkey", "text", "drag", "scroll"})
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
_QUEUE_LIMIT = 256
_LOGGER = logging.getLogger(__name__)


def _warn(message):
    try:
        _LOGGER.warning(message)
    except Exception:
        pass  # A custom logging handler cannot change an input result either.


def _producer_created_at():
    """Windows process creation FILETIME ticks, matching PID-liveness readers."""
    if sys.platform != "win32":
        return None
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        creation, exit_time, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if kernel.GetProcessTimes(kernel.GetCurrentProcess(), ctypes.byref(creation),
                                  ctypes.byref(exit_time), ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    except Exception:
        pass
    return None


class _Journal:
    def __init__(self, directory: Path):
        self.process_id = os.getpid()
        self.producer_created_at = _producer_created_at()
        self.directory = directory
        self.path = directory / f"input-{self.process_id}-{uuid.uuid4().hex}.jsonl"
        self._queue = queue.Queue(maxsize=_QUEUE_LIMIT)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._dropped = 0
        self._drop_reported = False
        self._write_errors = 0
        self._written = 0
        self._bytes_written = 0
        self._budget_exhausted = False
        self.max_bytes = MAX_JOURNAL_BYTES
        self._thread = threading.Thread(target=self._run, name="input-event-journal", daemon=True)
        self._thread.start()

    def submit(self, event):
        # No file operations or waits for space on the input execution thread.
        with self._lock:
            if self._stop.is_set():
                self._dropped += 1
            else:
                event["journal"] = {"dropped_before": self._dropped, "write_errors_before": self._write_errors}
                try:
                    self._queue.put_nowait(event)
                except queue.Full:
                    self._dropped += 1

    def _write(self, event):
        if self._budget_exhausted:
            raise _JournalFull
        payload = (json.dumps(event, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")
        with self.path.open("ab") as stream:
            size = stream.tell()
            with self._lock:
                self._bytes_written = size
            if size + len(payload) > self.max_bytes:
                raise _JournalFull
            stream.write(payload)
        with self._lock:
            self._bytes_written = size + len(payload)

    def _run(self):
        while not self._stop.is_set() or not self._queue.empty():
            try:
                event = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self._write(event)
            except _JournalFull:
                with self._lock:
                    first_full = not self._budget_exhausted
                    self._budget_exhausted = True
                    self._dropped += 1
                    self._stop.set()
                if first_full:
                    _warn("Input observation journal disk budget exhausted; observation is incomplete")
            except Exception:
                with self._lock:
                    self._write_errors += 1
                    first_error = self._write_errors == 1
                if first_error:
                    _warn("Input observation journal could not write an event; observation is incomplete")
            else:
                with self._lock:
                    self._written += 1
            finally:
                self._queue.task_done()
                with self._lock:
                    report_drop = self._dropped > 0 and not self._drop_reported
                    self._drop_reported = self._drop_reported or report_drop
                if report_drop:
                    _warn("Input observation journal dropped an event; observation is incomplete")

    def status(self):
        with self._lock:
            return {"enabled": True, "process_id": self.process_id, "path": str(self.path),
                    "dropped": self._dropped, "write_errors": self._write_errors,
                    "written": self._written, "pending": self._queue.unfinished_tasks,
                    "bytes_written": self._bytes_written, "max_bytes": self.max_bytes,
                    "budget_exhausted": self._budget_exhausted,
                    "closing": self._stop.is_set(), "writer_alive": self._thread.is_alive()}

    def close(self):
        self._stop.set()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=0.5)
        if self._thread.is_alive():
            _warn("Input observation journal shutdown has pending writes; observation may be incomplete")


class _JournalFull(Exception):
    pass


_journal = None
_journal_lock = threading.Lock()
_configuration_error = None


def _get_journal():
    global _journal, _configuration_error
    directory = os.environ.get(ENVIRONMENT_VARIABLE)
    if not directory:
        return None
    with _journal_lock:
        if _journal is not None and _journal.process_id == os.getpid():
            if Path(directory) != _journal.directory:
                if _configuration_error != "directory_changed_restart_required":
                    _warn("Input observation journal directory changed; restart the input process")
                _configuration_error = "directory_changed_restart_required"
                return None
            return _journal
        path = Path(directory)
        if not path.is_absolute() or not path.is_dir():
            if _configuration_error != "directory_must_exist_and_be_absolute":
                _warn("Input observation journal requires an existing absolute directory")
            _configuration_error = "directory_must_exist_and_be_absolute"
            return None
        _journal = _Journal(path)
        _configuration_error = None
        return _journal


def journal_status():
    """Read diagnostics without enabling the journal or opening an input device."""
    if _journal is None:
        return {"enabled": False, "configuration_error": _configuration_error}
    return {**_journal.status(), "configuration_error": _configuration_error}


def _close_journal():
    if _journal is not None:
        _journal.close()


atexit.register(_close_journal)


def _window():
    from screph_input.input_devices import desktop
    identity = desktop.foreground_identity()
    return {"hwnd": int(identity[0]), "pid": int(identity[1])} if identity is not None else None


class ActionObservation:
    def __init__(self, journal, action):
        self.journal = journal
        self.action = action
        self.first_dispatch = None
        self.last_dispatch = None
        self.dispatch_count = 0
        self.dispatch_phases = {}
        self.pause_wait_count = 0
        self.pause_wait_s = 0.0
        self.movement_replans = 0
        self.diagnostic = None
        self.window_read_errors = 0
        self.window_scope_changed = False
        self.completion = None

    def _read_window(self):
        try:
            return _window()
        except Exception:
            self.window_read_errors += 1
            return None

    def dispatch(self, phase='unspecified'):
        """Called after late guards immediately before an effect attempt."""
        try:
            window = self._read_window()
            stamp = {"timestamp": datetime.now(timezone.utc).isoformat(),
                     "monotonic_ns": time.monotonic_ns(), "window": window}
            if self.first_dispatch is None:
                self.first_dispatch = stamp
            elif window != self.first_dispatch["window"]:
                self.window_scope_changed = True
            self.last_dispatch = stamp
            self.dispatch_count += 1
            phase = phase if phase in {'move', 'mouse_down', 'key_down'} else 'unspecified'
            self.dispatch_phases[phase] = self.dispatch_phases.get(phase, 0) + 1
        except Exception:
            # Diagnostics cannot interrupt a prepared effect or cause a resend.
            pass

    def paused(self, seconds):
        try:
            self.pause_wait_count += 1
            self.pause_wait_s += max(0.0, float(seconds))
        except Exception:
            pass

    def movement_replanned(self):
        self.movement_replans += 1

    def diagnostics(self, value):
        """Freeze bounded metadata, never frames, typed text or a device handle."""
        try:
            raw = json.dumps(value, ensure_ascii=True, allow_nan=False)
            self.diagnostic = json.loads(raw) if len(raw) <= 32768 else {'error': 'diagnostic_size_bound'}
        except Exception:
            self.diagnostic = {'error': 'diagnostic_unavailable'}

    def complete(self):
        """Snapshot completion before the input owner releases its operation lock."""
        try:
            if self.first_dispatch is not None:
                self.completion = {"after_window": self._read_window(),
                                   "completed_timestamp": datetime.now(timezone.utc).isoformat(),
                                   "completed_monotonic_ns": time.monotonic_ns()}
        except Exception:
            pass

    def finish(self, status):
        try:
            if self.first_dispatch is None:
                return  # Validation/admission/guard veto is not a dispatch.
            self.journal.submit({
                "schema_version": 1, "event_id": uuid.uuid4().hex,
                "action": self.action, "status": status, "process_id": os.getpid(),
                "producer_created_at": self.journal.producer_created_at,
                **self.first_dispatch, "dispatch_count": self.dispatch_count,
                "dispatch_phases": dict(self.dispatch_phases),
                "pause": {"wait_count": self.pause_wait_count, "wait_s": self.pause_wait_s,
                          "movement_replans": self.movement_replans},
                "diagnostic": self.diagnostic,
                "last_dispatch": self.last_dispatch, **(self.completion or {}),
                "window_read_errors": self.window_read_errors,
                "window_scope_changed": self.window_scope_changed,
            })
        except Exception:
            _warn("Input observation journal could not enqueue an event; observation is incomplete")


def begin_action(action):
    """Return an observation only for an explicitly configured local journal."""
    try:
        if action not in ACTION_NAMES:
            raise ValueError("Unknown input observation action")
        journal = _get_journal()
        return ActionObservation(journal, action) if journal is not None else None
    except Exception:
        _warn("Input observation journal could not initialize")
        return None
