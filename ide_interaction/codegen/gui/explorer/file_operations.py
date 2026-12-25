"""GUI delivery for structural operations; workers never access editor objects."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock

from PySide6.QtCore import QCoreApplication, QFile, QObject, QRunnable, QThread, QThreadPool, Qt, Signal, Slot

from ...editor_documents.file_operations import FileOperationPlan, FileOperationResult, WorkspaceFileOperations
from ...editor_documents.write_guards import EditorFileOperationError, release_file_operation, reserve_file_operation

logger = logging.getLogger(__name__)


def move_to_system_trash(path: Path) -> str:
    target = QFile(str(path))
    if not target.moveToTrash():
        raise EditorFileOperationError("trash_failed", target.errorString())
    return target.fileName()


@dataclass
class _JobState:
    stop: Event = field(default_factory=Event)
    lock: Lock = field(default_factory=Lock)
    started: bool = False


class _Operation(QObject):
    def __init__(self, parent, plan, reservation):
        super().__init__(parent)
        self.plan = plan
        self.state = _JobState()
        self.reservation = reservation

    @Slot()
    def cancel(self):
        self.parent().cancel(self.plan.operation_id)


class _FileJob(QRunnable):
    def __init__(self, operation, deliver, trash):
        super().__init__()
        self.plan = operation.plan
        self.state = operation.state
        self.reservation = operation.reservation
        self.deliver = deliver
        self.trash = trash

    def run(self):
        with self.state.lock:
            if self.state.stop.is_set():
                # A queued cancellation already delivered its result on the
                # GUI thread and released the reservation. Do no I/O here.
                return
            self.state.started = True
        try:
            result = WorkspaceFileOperations().execute(
                self.plan, move_to_trash=self.trash, should_stop=self.state.stop.is_set,
                reservation=self.reservation,
            )
        except Exception as exc:
            logger.exception("codegen.file_operation.failed operation=%s", self.plan.operation_id)
            result = FileOperationResult(self.plan, False, "io_error", str(exc))
        self.deliver(result)


class FileOperationDispatcher(QObject):
    changed = Signal(object)
    completed = Signal(object)
    _worker_finished = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self._operations = {}
        self._trash = move_to_system_trash
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._worker_finished.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        parent.aboutToQuit.connect(self.cancel_all)

    def submit(self, plan: FileOperationPlan, *, owner: QObject) -> None:
        reservation = reserve_file_operation(plan.affected_paths, reject_dirty=plan.operation != "rename")
        operation = _Operation(self, plan, reservation)
        self._operations[plan.operation_id] = operation
        owner.destroyed.connect(operation.cancel)
        try:
            self._pool.start(_FileJob(operation, self._worker_finished.emit, self._trash))
        except Exception:
            self._operations.pop(plan.operation_id)
            release_file_operation(reservation)
            operation.deleteLater()
            raise

    def cancel(self, operation_id: str) -> None:
        operation = self._operations.get(operation_id)
        if operation is not None:
            with operation.state.lock:
                operation.state.stop.set()
                queued = not operation.state.started
            if queued:
                self._finish(FileOperationResult(operation.plan, False, "cancelled"))

    @Slot()
    def cancel_all(self):
        for operation in tuple(self._operations.values()):
            operation.cancel()

    @Slot(object)
    def _finish(self, result: FileOperationResult):
        operation = self._operations.pop(result.plan.operation_id)
        try:
            if result.success and result.plan.operation in {"rename", "trash"}:
                # Keep writes reserved until every GUI editor has rebound its
                # models. Subscribers are QObject slots on this GUI thread.
                self.changed.emit(result)
        finally:
            release_file_operation(operation.reservation)
            operation.deleteLater()
        self.completed.emit(result)


def file_operation_dispatcher() -> FileOperationDispatcher:
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("File operations require the application GUI event loop.")
    if QThread.currentThread() != app.thread():
        raise RuntimeError("File operations must be dispatched from the GUI thread.")
    dispatcher = getattr(app, "_codegen_file_operations", None)
    if dispatcher is None:
        dispatcher = FileOperationDispatcher(app)
        app._codegen_file_operations = dispatcher
    return dispatcher
