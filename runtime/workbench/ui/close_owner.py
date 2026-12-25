"""Retain one controller close outside the GUI until its worker has ended."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import threading

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot
from shiboken6 import isValid

from ui_common.application_shutdown import application_shutdown_barrier


logger = logging.getLogger("runtime.workbench.close")
_RETAINED_CLOSE_OWNERS: set["WorkbenchControllerCloseOwner"] = set()


@dataclass(frozen=True)
class WorkbenchCloseStatus:
    operation: int = 0
    busy: bool = False
    full_close: bool = False
    succeeded: bool = False
    error: Exception | None = None


class WorkbenchControllerCloseOwner:
    """Pure ownership survives destruction of the window and Qt coordinator."""

    def __init__(self, controller):
        self.controller = controller
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._result: tuple[int, bool, Exception | None] | None = None
        self._startup_error: Exception | None = None
        self._status = WorkbenchCloseStatus()
        self._full_requested = False
        self._closed = False
        self._subscription = None
        self._ui_retired = threading.Event()
        self._cleanup_callbacks = []
        _RETAINED_CLOSE_OWNERS.add(self)

    @property
    def status(self) -> WorkbenchCloseStatus:
        return self._status

    @property
    def cleanup_complete(self) -> bool:
        # The cached closed flag is set only by poll after actual thread end.
        return self._closed

    @property
    def ui_retired(self) -> bool:
        return self._ui_retired.is_set()

    def add_cleanup(self, callback) -> None:
        """Retain an owner resource until successful full controller drain."""
        with self._lock:
            if self._closed or self._worker is not None:
                raise RuntimeError("Cannot add resources after Workbench close started")
            self._cleanup_callbacks.append(callback)

    def bind_subscription(self, subscription) -> None:
        self._subscription = subscription

    def retire_ui(self) -> None:
        self._ui_retired.set()
        subscription, self._subscription = self._subscription, None
        if subscription is not None:
            try:
                subscription.close()
            except Exception:
                logger.exception("Failed to retire Workbench UI subscription")

    def request_close(self, *, full: bool = True) -> None:
        self.poll()
        with self._lock:
            if self._closed:
                return
            self._full_requested = self._full_requested or full
            if self._worker is not None:
                return  # One worker; a full-close request may escalate after it ends.
            operation = self._status.operation + 1
            full = self._full_requested
            self._result = None
            self._startup_error = None
            self._status = WorkbenchCloseStatus(operation, True, full)
            try:
                worker = threading.Thread(
                    target=self._run_close, args=(operation, full),
                    name=f"runtime-workbench-close-{operation}", daemon=True)
                self._worker = worker
                worker.start()
            except Exception as exc:
                self._startup_error = exc
                if self._worker is None or (self._worker.ident is None
                                            and not self._worker.is_alive()):
                    self._worker = None
                    self._full_requested = False
                    self._status = WorkbenchCloseStatus(operation, False, full, error=exc)

    def _run_close(self, operation: int, full: bool) -> None:
        error = None
        try:
            if full:
                self.controller.close()
                while self._cleanup_callbacks:
                    self._cleanup_callbacks[0]()
                    self._cleanup_callbacks.pop(0)
            else:
                self.controller.close_active()
        except Exception as exc:
            error = exc
        with self._lock:
            self._result = operation, full, self._startup_error or error

    def poll(self) -> WorkbenchCloseStatus:
        if not self._lock.acquire(blocking=False):
            return self._status
        try:
            if (self._worker is not None and self._result is not None
                    and not self._worker.is_alive()):
                operation, full, error = self._result
                self._worker = None
                self._result = None
                self._status = WorkbenchCloseStatus(operation, False, full, error is None, error)
                if full or error is not None:
                    self._full_requested = False
                if full and error is None:
                    self._closed = True
                    _RETAINED_CLOSE_OWNERS.discard(self)
            return self._status
        finally:
            self._lock.release()

    def escalate_full_close(self) -> bool:
        if (self._full_requested and self._worker is None and self._status.succeeded
                and not self._status.full_close):
            self.request_close(full=True)
            return True
        return False

    def advance(self) -> WorkbenchCloseStatus:
        self.poll()
        self.escalate_full_close()
        return self._status

    def is_stopped(self) -> bool:
        # The barrier may outlive the QObject timer. This query only checks
        # cached results and actual thread end, and may launch an already
        # requested full close after an active-target close has completed.
        self.advance()
        return self._closed is True


def close_destroyed_workbench(owner: WorkbenchControllerCloseOwner, barrier) -> None:
    """No access to the deleted widget or a deleted application QObject."""
    owner.retire_ui()
    app = QCoreApplication.instance()
    if (app is not None and isValid(app) and isValid(barrier)
            and QThread.currentThread() is app.thread()):
        try:
            barrier.release(owner)
            return
        except RuntimeError:
            pass
    owner.request_close(full=True)


class RunInspectionCloser(QObject):
    """App-owned GUI polling of a pure close owner; no joins in Qt slots."""

    changed = Signal(object)
    completed = Signal(object)

    def __init__(self, controller):
        barrier = application_shutdown_barrier()
        super().__init__(barrier.parent())
        self.owner = WorkbenchControllerCloseOwner(controller)
        self.barrier = barrier
        self._reported = self.owner.status
        self._completed_operation = 0
        barrier.retain(self.owner, request_stop=self.owner.request_close,
                       is_stopped=self.owner.is_stopped)
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self.destroyed.connect(
            lambda *_args, owner=self.owner, barrier=barrier:
            close_destroyed_workbench(owner, barrier))

    def request_close(self, *, full: bool) -> None:
        self.owner.request_close(full=full)
        self._poll()

    @Slot()
    def _poll(self) -> None:
        status = self.owner.advance()
        if status is not self._reported:
            self._reported = status
            self.changed.emit(status)
        if status.operation and not status.busy and status.operation != self._completed_operation:
            self._completed_operation = status.operation
            self.completed.emit(status)
        if self.owner.cleanup_complete is True:
            self.owner.retire_ui()
            if isValid(self.barrier):
                self.barrier.forget(self.owner)
            self._timer.stop()
            self.deleteLater()


__all__ = ["RunInspectionCloser", "WorkbenchControllerCloseOwner", "WorkbenchCloseStatus",
           "close_destroyed_workbench"]
