"""Application-owned QThread retention until exact, nonblocking native join."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot
from shiboken6 import isValid

from .application_shutdown import application_shutdown_barrier


class ShutdownThread(QObject):
    """Keep a thread and worker wrappers alive beyond their requesting UI.

    ``finished`` is emitted after wait(0) succeeds, including native TLS cleanup.
    QThread.finished alone never admits destruction or application exit.
    """

    finished = Signal()

    def __init__(self, thread: QThread, *workers: QObject,
                 request_stop: Callable[[], object], owner: QObject | None = None):
        super().__init__(QCoreApplication.instance())
        self.thread = thread
        self._workers = workers
        self._request_stop = request_stop
        self._barrier = application_shutdown_barrier()
        self._native_joined = False
        self._finish_announced = False
        self._stop_requested = False
        self._cleanup_error = ''
        thread.setParent(self)
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        thread.finished.connect(self._thread_finished)
        self._barrier.retain(self, request_stop=self._stop,
                             is_stopped=self.cleanup_complete)
        if owner is not None:
            owner.destroyed.connect(self.release)

    @property
    def native_joined(self) -> bool:
        return self._native_joined

    def cleanup_complete(self) -> bool:
        if self._cleanup_error:
            raise RuntimeError(self._cleanup_error)
        return self._native_joined

    @Slot()
    def release(self) -> None:
        self._barrier.release(self)

    @Slot()
    def _stop(self) -> None:
        if self._stop_requested:
            return
        self._stop_requested = True
        # Normal completion still needs a native join, but no cancellation.
        try:
            if not self._finish_announced:
                self._request_stop()
                self.thread.quit()
        finally:
            self._timer.start()

    @Slot()
    def _thread_finished(self) -> None:
        self._finish_announced = True
        self.release()
        self._poll()

    @Slot()
    def _poll(self) -> None:
        if self._native_joined:
            return
        if not isValid(self.thread):
            self._cleanup_error = 'shutdown_thread_deleted_before_native_join'
            self._timer.stop()
            return
        if not self.thread.wait(0):
            return
        self._native_joined = True
        self._timer.stop()
        self._barrier.forget_tasks(self.thread)
        self.finished.emit()
        self._barrier.forget(self)
        self.thread.deleteLater()
        self.deleteLater()
