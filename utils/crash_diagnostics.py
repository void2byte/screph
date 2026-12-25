"""Bounded evidence written before a crash, independently of native handlers."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import faulthandler
import json
import logging
import os
from pathlib import Path
import platform
import re
import sys
import tempfile
import threading
from time import monotonic

from utils.file_publication import publish_staged_file, write_json_atomic, write_text_atomic


logger = logging.getLogger(__name__)
_watchdog_ownership_lock = threading.Lock()
_watchdog_owner = None
BREADCRUMB_LIMIT = 128
BREADCRUMB_JOURNAL_NAME = "breadcrumbs.jsonl"
BREADCRUMB_FORMAT = "screph.crash-breadcrumbs.v2"
# The journal is appended to and compacted back to the in-memory ring when it
# holds this many events: one durable rewrite per ~3 * LIMIT appends.
_JOURNAL_COMPACT_AT = BREADCRUMB_LIMIT * 4
_LABEL = re.compile(r"[\w .:()\-]+", re.ASCII)
_CONTEXT_LABELS = frozenset({
    "receiver_class", "object_name", "window_class", "window_object_name",
    "button", "key", "exception_type", "hook", "thread_name", "category",
})
_CONTEXT_NUMBERS = frozenset({"x", "y", "line", "exit_code"})
_GUI_LABELS = frozenset({
    "active_window_class", "active_window_object_name", "active_popup_class",
    "active_popup_object_name", "active_modal_class", "active_modal_object_name",
    "qt_platform", "qt_version",
})
_EVENT_KINDS = frozenset({
    "session.started", "session.stopping", "exception.unhandled", "exception.handled",
    "gui.mouse_press", "gui.mouse_release", "gui.mouse_double_click",
    "gui.window_show", "gui.window_hide", "gui.window_close", "gui.navigation_key",
    "gui.started", "gui.stopping", "qt.warning", "qt.critical",
})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _label(value: object) -> str:
    # No arbitrary repr(), paths, URLs, widget text, key text or configuration.
    if not isinstance(value, str) or len(value) > 96:
        return ""
    return value if _LABEL.fullmatch(value) else ""


def _fields(value: dict | None, labels: frozenset[str], numbers: frozenset[str]) -> dict:
    if not isinstance(value, dict):
        return {}
    result = {}
    for key in labels:
        label = _label(value.get(key))
        if key == "key" and label not in {"Return", "Enter", "Escape"}:
            continue
        if label:
            result[key] = label
    for key in numbers:
        number = value.get(key)
        if type(number) is int and -(2 ** 63) <= number < 2 ** 64:
            result[key] = number
    return result


def read_breadcrumbs(report_dir: Path) -> list[dict]:
    """Return the last ``BREADCRUMB_LIMIT`` events of a report's journal.

    A process killed in the middle of an append leaves a torn last line; it
    and any other unparsable line are skipped instead of losing the journal.
    """
    try:
        text = (Path(report_dir) / BREADCRUMB_JOURNAL_NAME).read_text("utf-8")
    except OSError:
        return []
    events: list[dict] = []
    for line in text.splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("sequence"), int):
            events.append(value)
    return events[-BREADCRUMB_LIMIT:]


def _process_resources() -> dict:
    # psutil is part of the Windows runtime; other runtimes can report absence.
    try:
        import psutil
    except ImportError:
        return {"status": "unavailable"}
    try:
        process = psutil.Process()
        with process.oneshot():
            memory = process.memory_info()
            cpu = process.cpu_times()
            result = {
                "status": "available", "rss_bytes": memory.rss, "vms_bytes": memory.vms,
                "native_thread_count": process.num_threads(),
                "cpu_user_seconds": cpu.user, "cpu_system_seconds": cpu.system,
            }
            if os.name == "nt":
                result["handle_count"] = process.num_handles()
            return result
    except (psutil.Error, OSError) as error:
        return {"status": "error", "error_type": type(error).__name__}


class GuiHeartbeatWatchdog:
    """Managed-session thread dumps without taking faulthandler's global timer.

    Python cannot query ownership of dump_traceback_later. This observer never
    calls it, cancels it, or changes the process crash handler. Its own thread
    and file remain owned until the thread has stopped.
    """

    def __init__(self, path: Path, *, stale_seconds: float = 50.0) -> None:
        if not 0 < stale_seconds < float("inf"):
            raise ValueError("Heartbeat timeout must be finite and positive")
        self.path = Path(path)
        self.stale_seconds = float(stale_seconds)
        self._condition = threading.Condition()
        self._stopped = False
        self._last_heartbeat = monotonic()
        self._dumped = False
        self._thread = None
        self._stream = None

    def start(self) -> bool:
        global _watchdog_owner
        with _watchdog_ownership_lock:
            if self._thread is not None or self._stopped or _watchdog_owner is not None:
                return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._stream = self.path.open("w", encoding="utf-8")
            self._last_heartbeat = monotonic()
            self._thread = threading.Thread(target=self._watch, name="test-lab-gui-watchdog", daemon=True)
            _watchdog_owner = self
            try:
                self._thread.start()
            except BaseException:
                _watchdog_owner = None
                self._stream.close()
                self._thread = None
                raise
        return True

    def heartbeat(self) -> None:
        with self._condition:
            if self._stopped:
                return
            self._last_heartbeat = monotonic()
            self._dumped = False
            self._condition.notify_all()

    def close(self) -> bool:
        with self._condition:
            self._stopped = True
            self._condition.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=2)
            return not self._thread.is_alive()
        return True

    def _watch(self) -> None:
        global _watchdog_owner
        try:
            while True:
                with self._condition:
                    while not self._stopped:
                        remaining = self.stale_seconds - (monotonic() - self._last_heartbeat)
                        if not self._dumped and remaining <= 0:
                            self._dumped = True
                            break
                        self._condition.wait(None if self._dumped else remaining)
                    if self._stopped:
                        return
                self._stream.write(f"Managed Test Lab GUI heartbeat stale: {_now()}\n")
                self._stream.flush()
                faulthandler.dump_traceback(file=self._stream, all_threads=True)
                self._stream.flush()
        except Exception as error:
            logger.warning("Test Lab GUI watchdog stopped: %s", type(error).__name__)
        finally:
            self._stream.close()
            with _watchdog_ownership_lock:
                if _watchdog_owner is self:
                    _watchdog_owner = None


class CrashDiagnostics:
    """One manager owns this recorder and serializes writes with its session lock."""

    def __init__(self, report_dir: Path, *, all_threads: bool) -> None:
        self.report_dir = report_dir
        self.all_threads = all_threads
        self.started = monotonic()
        self.events: deque[dict] = deque(maxlen=BREADCRUMB_LIMIT)
        self.sequence = 0
        self.gui_state: dict = {}
        self.gui_heartbeat_at = ""
        self.last_error = ""
        self.write_failures = 0
        self._journal = None
        self._journal_events = 0

    @property
    def journal_path(self) -> Path:
        return self.report_dir / BREADCRUMB_JOURNAL_NAME

    def _failed(self, operation: str, error: Exception) -> bool:
        message = f"{operation}: {type(error).__name__}"
        self.write_failures += 1
        if message != self.last_error:
            self.last_error = message
            logger.warning("Crash diagnostics could not save %s", operation, exc_info=True)
        return False

    def breadcrumb(self, kind: str, context: dict | None = None) -> bool:
        if not isinstance(kind, str) or kind not in _EVENT_KINDS:
            return False
        self.sequence += 1
        event = {
            "sequence": self.sequence, "captured_at": _now(),
            "elapsed_ms": int((monotonic() - self.started) * 1000), "kind": kind,
            "thread_ident": threading.get_ident(), "native_thread_id": threading.get_native_id(),
            "context": _fields(context, _CONTEXT_LABELS, _CONTEXT_NUMBERS),
        }
        self.events.append(event)
        try:
            # Trade-off, measured 2026-12-19: rewriting the whole ring with a
            # temp file, fsync and publication cost 5-10 ms per event in the
            # GUI thread (50-90 ms per click). The event is still written
            # synchronously, before the widget receives it: one compact line
            # appended to an already open file and flushed to the operating
            # system. That survives a crash, abort or os._exit of this
            # process, which is what breadcrumbs are for. Only a power loss or
            # OS crash can lose the unsynced tail; a background writer would
            # instead lose the very event that crashed the GUI thread. A torn
            # last line is skipped by read_breadcrumbs(). The durable,
            # atomic rewrite happens on first use, after a failed append and
            # when the journal is compacted back to the in-memory ring.
            if self._journal is None or self._journal_events >= _JOURNAL_COMPACT_AT:
                self._rewrite_journal()
            else:
                self._journal.write(
                    json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    + "\n"
                )
                self._journal.flush()
                self._journal_events += 1
            return True
        except Exception as error:
            # The next breadcrumb republishes the whole ring atomically.
            self.close()
            return self._failed("breadcrumbs", error)

    def _rewrite_journal(self) -> None:
        self.close()
        header = {"format": BREADCRUMB_FORMAT, "limit": BREADCRUMB_LIMIT}
        lines = [json.dumps(header, separators=(",", ":"))]
        lines.extend(
            json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            for event in self.events
        )
        write_text_atomic(self.journal_path, "\n".join(lines) + "\n", overwrite=True)
        self._journal = self.journal_path.open("a", encoding="utf-8", newline="\n")
        self._journal_events = len(self.events)

    def close(self) -> None:
        """Release the journal handle; Windows cannot delete an open report."""
        journal, self._journal = self._journal, None
        if journal is not None:
            try:
                journal.close()
            except OSError:
                pass

    def snapshot(self, gui_state: dict | None = None) -> bool:
        try:
            if gui_state is not None:
                self.gui_state = _fields(gui_state, _GUI_LABELS, frozenset({"gui_thread_ident"}))
                self.gui_heartbeat_at = _now()
            threads = threading.enumerate()
            versions = {}
            for name in ("PySide6", "shiboken6", "cv2", "numpy", "PIL"):
                module = sys.modules.get(name)
                version = _label(vars(module).get("__version__")) if module is not None else ""
                if version:
                    versions[name] = version
            write_json_atomic(self.report_dir / "runtime_state.json", {
                "format": "screph.crash-runtime.v1", "captured_at": _now(),
                "elapsed_ms": int((monotonic() - self.started) * 1000),
                "pid": os.getpid(), "parent_pid": os.getppid(),
                "python_implementation": platform.python_implementation(),
                "python_version": platform.python_version(), "pointer_bits": 64 if sys.maxsize > 2 ** 32 else 32,
                "loaded_library_versions": versions, "resources": _process_resources(),
                "python_thread_count": len(threads),
                "threads": [{
                    "name": _label(thread.name), "ident": thread.ident,
                    "ident_hex": hex(thread.ident) if thread.ident is not None else "",
                    "native_id": thread.native_id, "daemon": thread.daemon,
                } for thread in threads[:128]],
                "gui_heartbeat_at": self.gui_heartbeat_at, "gui": self.gui_state,
                "write_failures": self.write_failures, "last_write_error": self.last_error,
            }, overwrite=True)
            return True
        except Exception as error:
            return self._failed("runtime snapshot", error)

    def capture_threads(self) -> bool:
        """Keep the most recent exception's other threads without locals or repr()."""
        staging = None
        try:
            descriptor, name = tempfile.mkstemp(prefix=".threads.", suffix=".tmp", dir=self.report_dir)
            staging = Path(name)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(f"Exception-time thread snapshot: {_now()}\n")
                stream.flush()
                faulthandler.dump_traceback(file=stream, all_threads=self.all_threads)
                stream.flush()
                os.fsync(stream.fileno())
            publish_staged_file(staging, self.report_dir / "threads.log", overwrite=True)
            return True
        except Exception as error:
            return self._failed("thread snapshot", error)
        finally:
            if staging is not None:
                try:
                    staging.unlink(missing_ok=True)
                except OSError:
                    pass
