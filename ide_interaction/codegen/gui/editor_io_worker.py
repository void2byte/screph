"""Keep document I/O off the GUI thread and alive until its real completion."""

from dataclasses import dataclass, field
from threading import Event, Lock
from uuid import uuid4

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QRunnable,
    QThreadPool,
    Qt,
    Signal,
    Slot,
)

from ..editor_documents.save_operations import perform_document_io
from ..editor_documents.write_guards import (
    release_file_operation,
    reserve_file_operation,
)
from utils.qt_threading import require_qt_gui_thread


@dataclass
class _WorkState:
    stop: Event = field(default_factory=Event)
    lock: Lock = field(default_factory=Lock)
    started: bool = False
    finished: bool = False


class _IoRequest(QObject):
    def __init__(self, service, plans, callback, reservation, authorize_worker=None):
        super().__init__(service)
        self.key, self.plans = uuid4().hex, tuple(plans)
        self.callback, self.reservation = callback, reservation
        self.state = _WorkState()
        self.authorize_worker = authorize_worker

    @Slot()
    def abandon(self):
        self.callback = None
        self.cancel()

    def cancel(self):
        with self.state.lock:
            if self.state.finished:
                return
            self.state.stop.set()
            queued = not self.state.started
        if queued:
            self.parent()._finish((self.key, (), "Document operation cancelled."))


class _IoJob(QRunnable):
    def __init__(self, request, deliver):
        super().__init__()
        self.key, self.plans, self.reservation = (
            request.key,
            request.plans,
            request.reservation,
        )
        self.state, self.deliver = request.state, deliver
        self.authorize_worker = request.authorize_worker

    def run(self):
        with self.state.lock:
            if self.state.stop.is_set():
                return
            self.state.started = True
        written, error = [], ""
        try:
            for plan in self.plans:
                if self.state.stop.is_set():
                    error = "Document operation cancelled. Files already saved remain on disk."
                    break
                result = perform_document_io(
                    plan,
                    reservation=self.reservation,
                    should_stop=self.should_stop,
                )
                written.append(result)
                if result.cleanup_error:
                    error = result.cleanup_error
                    break
        except Exception as exc:
            error = str(exc)
        self.deliver((self.key, tuple(written), error))

    def should_stop(self):
        if self.authorize_worker is not None:
            self.authorize_worker()
        return self.state.stop.is_set()


class EditorIoDispatcher(QObject):
    _completed = Signal(object)

    def __init__(self, app):
        super().__init__(app)
        self.requests = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._completed.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        app.aboutToQuit.connect(self.cancel_all)

    def submit(self, plans, callback, *, owner, authorize_worker=None):
        if not require_qt_gui_thread("Codegen document I/O submission"):
            raise RuntimeError(
                "Document operations must be submitted on the GUI thread."
            )
        plans = tuple(plans)
        paths = [plan.target for plan in plans]
        paths.extend(
            plan.snapshot.file_path for plan in plans if plan.snapshot.file_path
        )
        reservation = reserve_file_operation(paths)
        request = _IoRequest(self, plans, callback, reservation, authorize_worker)
        self.requests[request.key] = request
        owner.destroyed.connect(request.abandon)
        try:
            self.pool.start(_IoJob(request, self._completed.emit))
        except Exception:
            self.requests.pop(request.key)
            release_file_operation(reservation)
            request.deleteLater()
            raise
        return request

    @Slot()
    def cancel_all(self):
        for request in tuple(self.requests.values()):
            request.cancel()

    @Slot(object)
    def _finish(self, result):
        key, written, error = result
        request = self.requests.pop(key, None)
        if request is None:
            return
        with request.state.lock:
            request.state.finished = True
        try:
            if request.callback is not None:
                request.callback(written, error)
        finally:
            release_file_operation(request.reservation)
            request.deleteLater()


def editor_io_dispatcher():
    if not require_qt_gui_thread("Codegen document I/O dispatcher"):
        raise RuntimeError("Document operations require the application GUI thread.")
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("Editor saves require the application event loop.")
    service = getattr(app, "_codegen_editor_io", None)
    if service is None:
        service = EditorIoDispatcher(app)
        app._codegen_editor_io = service
    return service
