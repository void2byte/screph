"""Application-owned Qt publication for a retained Learning process worker."""
from __future__ import annotations

from queue import Empty
import weakref

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot
from shiboken6 import isValid

from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.cleanup_notice import CleanupNotice
from .training_process_worker import (
    MAX_PENDING_EVENTS, TrainingProcessRequest, TrainingProcessResult, TrainingProcessWorker,
)


class _ProcessThread(QThread):
    def __init__(self, worker):
        super().__init__()  # A panel never owns this native thread's lifetime.
        self.worker = worker

    def run(self):
        self.worker.run()


class _LaneRegistry(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.lanes = set()


def _registry():
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("Training process lanes require a Qt application")
    registry = getattr(app, "_training_process_registry", None)
    if registry is None or not isValid(registry):
        registry = _LaneRegistry(app)
        app._training_process_registry = registry
    return registry


class TrainingProcessLane(QObject):
    """Keep original worker/tree/leases through UI deletion and cleanup retry.

    ``finished`` is emitted only after full worker cleanup AND native QThread
    end. Stop invalidates event delivery synchronously; it does no native work.
    """
    event = Signal(object, object)
    finished = Signal(object)
    cleanup_blocked = Signal(object, str)

    def __init__(self, owner: QObject, *, worker_factory=TrainingProcessWorker, thread_factory=_ProcessThread):
        registry = _registry()
        super().__init__(registry)
        self._registry = registry
        self._worker_factory = worker_factory
        self._thread_factory = thread_factory
        self._worker = None
        self._thread = None
        self._request = None
        self._closed = False
        self._accept_events = True
        self._cleanup_error = None
        self._start_failed = False
        self._barrier = application_shutdown_barrier()
        self._notice = CleanupNotice(self._registry, self.retry_cleanup)
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        # No closure over owner: the app can retain this lane after UI deletion.
        owner.destroyed.connect(self.close)
        self._owner = weakref.ref(owner)

    @property
    def cleanup_complete(self):
        return self._thread is None and self._worker is None

    @property
    def active_request(self):
        return self._request

    @property
    def cleanup_error_code(self):
        return self._cleanup_error

    def start(self, request, **worker_options):
        if self._closed or self._barrier.quitting:
            raise RuntimeError("Training process lane is closing")
        if not self.cleanup_complete:
            raise RuntimeError("A Learning process is still owned")
        if type(request) is not TrainingProcessRequest:
            raise TypeError("An exact TrainingProcessRequest is required")
        worker = self._worker_factory(request, **worker_options)
        thread = self._thread_factory(worker)
        thread.finished.connect(self._poll)
        try:
            self._barrier.retain(self, request_stop=self.close, is_stopped=lambda: self.cleanup_complete)
        except BaseException:
            thread.deleteLater()
            raise
        self._worker, self._thread, self._request = worker, thread, request
        self._accept_events = True
        self._cleanup_error = None
        self._start_failed = False
        self._registry.lanes.add(self)
        self._timer.start()
        try:
            thread.start()
        except BaseException:
            self._start_failed = True
            worker._fail("training_thread_start_failed", "Background process thread did not start")
            worker.request_stop()
            # Even a start raising after native creation retains the original.
            # A never-started worker has no resources; poll can prove that case.
            raise

    def request_stop(self):
        self._accept_events = False
        if self._worker is not None:
            self._worker.request_stop()

    @Slot()
    def close(self):
        self._closed = True
        self.request_stop()
        if self._cleanup_error:
            self._notice.present(self._cleanup_error, closing=True)
        if self.cleanup_complete:
            self.deleteLater()

    def retry_cleanup(self):
        if self._worker is None:
            return False
        if self._start_failed and self._thread.wait(0) and self._worker._worker_id is None:
            # No native worker ever ran, so start the SAME retained cleanup
            # worker with latched stop. Temporary leases still need release.
            try:
                self._thread.start()
            except BaseException:
                return False
            self._start_failed = False
        self._worker.retry_cleanup()
        return True

    @Slot()
    def _poll(self):
        thread, worker, request = self._thread, self._worker, self._request
        if thread is None:
            return
        owner = self._owner()
        publish = owner is not None and isValid(owner) and not self._closed
        for _ in range(MAX_PENDING_EVENTS):
            try:
                event = worker.events.get_nowait()
            except Empty:
                break
            if publish and self._accept_events:
                self.event.emit(request, event)
        stopped = thread.wait(0)
        result = worker.result if stopped else None
        code = worker.cleanup_error_code
        if stopped and result is None:
            code = code or ("training_thread_start_failed" if self._start_failed
                            else "training_worker_completion_missing")
        elif stopped and result.cleanup_complete is not True:
            code = code or "training_worker_cleanup_incomplete"
        if code != self._cleanup_error:
            self._cleanup_error = code
            if code is not None:
                self._notice.present(code, closing=self._closed or not publish or self._barrier.quitting)
                self.cleanup_blocked.emit(request, code)
        if not stopped:
            return
        if result is None:
            # The thread must provide a proof, not merely emit finished.
            return
        if result.cleanup_complete is not True:
            return
        self._thread = self._worker = self._request = None
        self._timer.stop()
        self._registry.lanes.discard(self)
        self._barrier.forget(self)
        self._notice.clear()
        thread.deleteLater()
        if publish:
            self.finished.emit(result)
        if self._closed or not publish:
            self.deleteLater()


__all__ = ["TrainingProcessLane", "TrainingProcessRequest", "TrainingProcessResult"]
