"""Test-session observers for failures that never create a dialog."""

import logging
import sys
import threading
import traceback
from time import monotonic

from PySide6.QtCore import QObject, QTimer, QtMsgType, Signal, qInstallMessageHandler

from .contracts import utc_now
from .expectations import Expectations
from utils.crash_diagnostics import GuiHeartbeatWatchdog


class _ExceptionLogHandler(logging.Handler):
    def __init__(self, owner):
        super().__init__(logging.ERROR)
        self.owner = owner

    def emit(self, record):
        if record.exc_info and not getattr(self.owner._local, "forwarding", False):
            self.owner.record("logging.exception", record.getMessage(), record.exc_info)


class RuntimeDiagnostics(QObject):
    fault = Signal(object)

    def __init__(self, parent=None, *, watchdog_path=None):
        super().__init__(parent)
        self.records = []
        self.expectations = Expectations()
        self._lock = threading.RLock()
        self._local = threading.local()
        self._started = False
        self._watchdog_path = watchdog_path
        self._watchdog = None
        self._handler = _ExceptionLogHandler(self)
        self._clock = monotonic()
        self.max_event_loop_gap_ms = 0.0
        self.heartbeat = QTimer(self)
        self.heartbeat.setInterval(100)
        self.heartbeat.timeout.connect(self._beat)

    def start(self):
        if self._started:
            return
        self._started = True
        self._old_sys, self._old_thread = sys.excepthook, threading.excepthook
        self._old_unraisable = sys.unraisablehook
        sys.excepthook, threading.excepthook = self._sys_exception, self._thread_exception
        sys.unraisablehook = self._unraisable
        self._old_qt = qInstallMessageHandler(self._qt_message)
        logging.getLogger().addHandler(self._handler)
        if self._watchdog_path is not None:
            try:
                # Capture the blocked stack during the short stalls reported by
                # demonstration timing, before the GUI resumes and loses it.
                watchdog = GuiHeartbeatWatchdog(self._watchdog_path, stale_seconds=5)
                if watchdog.start():
                    self._watchdog = watchdog
            except BaseException:
                self.close()
                raise
        self.heartbeat.start()

    def close(self):
        if not self._started:
            return
        self._started = False
        self.heartbeat.stop()
        if self._watchdog is not None:
            if not self._watchdog.close():
                logging.getLogger(__name__).warning("Test Lab GUI watchdog has not finished its thread dump")
            self._watchdog = None
        if sys.excepthook == self._sys_exception:
            sys.excepthook = self._old_sys
        if threading.excepthook == self._thread_exception:
            threading.excepthook = self._old_thread
        if sys.unraisablehook == self._unraisable:
            sys.unraisablehook = self._old_unraisable
        qInstallMessageHandler(self._old_qt)
        logging.getLogger().removeHandler(self._handler)

    def _beat(self):
        now = monotonic()
        self.max_event_loop_gap_ms = max(self.max_event_loop_gap_ms, (now-self._clock)*1000)
        self._clock = now
        if self._watchdog is not None:
            self._watchdog.heartbeat()

    def reset_timing(self):
        self._clock = monotonic()
        self.max_event_loop_gap_ms = 0.0

    def record(self, kind, message, exc_info=None):
        if getattr(self._local, "recording", False):
            return
        self._local.recording = True
        try:
            self._record(kind, message, exc_info)
        finally:
            self._local.recording = False

    def _record(self, kind, message, exc_info=None):
        message = str(message)[:4000]
        expected = self.expectations.consume(kind, message)
        record = {"kind": kind, "message": message, "expected": expected,
                  "timestamp": utc_now(), "traceback": ""}
        if exc_info:
            record["traceback"] = "".join(traceback.format_exception(*exc_info))[-8000:]
        with self._lock:
            if len(self.records) >= 2000:
                return  # The first unexpected failure already stops its scenario.
            self.records.append(record)
        self._emit_fault(record)

    def _emit_fault(self, record):
        try:
            self.fault.emit(record)
        except RuntimeError as error:
            if "deleted" not in str(error).lower():
                raise

    def failures_since(self, cursor):
        with self._lock:
            return [dict(item) for item in self.records[cursor:] if not item["expected"]]

    def _forward(self, callback, *args):
        self._local.forwarding = True
        try:
            if callback is not None:
                callback(*args)
        finally:
            self._local.forwarding = False

    def _sys_exception(self, kind, value, tb):
        self.record("python.exception", f"{kind.__name__}: {value}", (kind, value, tb))
        self._forward(self._old_sys, kind, value, tb)

    def _thread_exception(self, args):
        self.record("thread.exception", f"{args.exc_type.__name__}: {args.exc_value}",
                    (args.exc_type, args.exc_value, args.exc_traceback))
        self._forward(self._old_thread, args)

    def _unraisable(self, args):
        self.record("python.unraisable", f"{args.exc_type.__name__}: {args.exc_value}",
                    (args.exc_type, args.exc_value, args.exc_traceback))
        self._forward(self._old_unraisable, args)

    def _qt_message(self, kind, context, message):
        lifecycle_error = any(token in message for token in (
            "Destroyed while thread is still running", "Cannot create children for a parent",
            "Cannot queue arguments", "Timers cannot be", "already deleted",
        ))
        if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg) or lifecycle_error:
            self.record("qt.error", message)
        self._forward(self._old_qt, kind, context, message)
