"""Own media import threads independently of timeline and preview state."""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QEventLoop, QObject, QThread, QTimer, Signal, Slot

from ..domain.external_sources import MediaSourceSpec
from .media_import import MediaImportResult, import_media_sources

logger = logging.getLogger(__name__)
# Native decoders may outlive their UI owner after cooperative cancellation.
# Retain only the thread and its input, never the SourceController or widgets.
_RUNNING_IMPORTS: set[_MediaImportThread] = set()


class _MediaImportThread(QThread):
    progress = Signal(int, str, str)

    def __init__(
        self, job_id: int, operation: str, specs: list[MediaSourceSpec],
        backend: str, success_message: str,
    ) -> None:
        super().__init__()
        self.job_id = job_id
        self.operation = operation
        self._specs = list(specs)
        self._backend = backend
        self._success_message = success_message
        self.result: MediaImportResult | None = None

    def run(self) -> None:
        self.result = import_media_sources(
            job_id=self.job_id, operation=self.operation, specs=self._specs,
            backend=self._backend, success_message=self._success_message,
            status_callback=lambda message: self.progress.emit(
                self.job_id, self.operation, message,
            ),
        )

    @Slot()
    def dispose(self) -> None:
        _RUNNING_IMPORTS.discard(self)
        self.deleteLater()


class MediaImportJobs(QObject):
    """Filter superseded jobs and deliver their replacement on the GUI thread."""

    progress = Signal(int, str, str)
    finished = Signal(object)
    idle = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._jobs: dict[int, _MediaImportThread] = {}
        self._next_id = 0
        self._active_id: int | None = None
        self._closed = False
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._emit_idle_if_settled)
        jobs = self._jobs

        def cancel_on_destroy(*_args) -> None:
            for thread in jobs.values():
                thread.requestInterruption()

        self.destroyed.connect(cancel_on_destroy)

    @property
    def job_ids(self) -> tuple[int, ...]:
        return tuple(self._jobs)

    def start(
        self, specs: list[MediaSourceSpec], *, operation: str,
        backend: str, success_message: str,
    ) -> int:
        if self._closed:
            raise RuntimeError("Media import controller is closed.")
        self.cancel()
        self._next_id += 1
        job_id = self._next_id
        thread = _MediaImportThread(job_id, operation, specs, backend, success_message)
        thread.progress.connect(self._on_progress)
        thread.finished.connect(self._on_finished)
        # The QThread object lives on the GUI thread. This slot also runs if its
        # former UI owner has been destroyed and its connections were removed.
        thread.finished.connect(thread.dispose)
        self._jobs[job_id] = thread
        self._active_id = job_id
        self._idle_timer.stop()
        _RUNNING_IMPORTS.add(thread)
        thread.start()
        return job_id

    @Slot()
    def _emit_idle_if_settled(self) -> None:
        # A finished-result consumer may synchronously cancel and start a new
        # import. An empty registry during that handoff is not a settled idle.
        if not self._jobs:
            self.idle.emit()

    @Slot(int, str, str)
    def _on_progress(self, job_id: int, operation: str, message: str) -> None:
        if not self._closed and job_id == self._active_id:
            self.progress.emit(job_id, operation, message)

    @Slot()
    def _on_finished(self) -> None:
        thread = self.sender()
        if not isinstance(thread, _MediaImportThread):
            return
        job = self._jobs.pop(thread.job_id, None)
        if job is not None and not self._closed and thread.job_id == self._active_id:
            self._active_id = None
            result = thread.result or MediaImportResult(
                thread.job_id, thread.operation, False, [], "",
                error_message="Media import thread finished without a result.",
            )
            self.finished.emit(result)
        if not self._jobs:
            self._idle_timer.start(0)

    def cancel(self, *, timeout_ms: int = 0) -> bool:
        self._active_id = None
        jobs = tuple(self._jobs.items())
        for _job_id, thread in jobs:
            thread.requestInterruption()
        # One deadline for the whole group, including superseded decoders.
        deadline = time.monotonic() + max(0, timeout_ms) / 1000
        stopped = True
        for job_id, thread in jobs:
            if timeout_ms > 0 and thread.isRunning():
                remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
                thread.wait(remaining_ms)
            if thread.isRunning():
                stopped = False
            else:
                self._jobs.pop(job_id, None)
        if not self._jobs:
            self._idle_timer.start(0)
        return stopped

    def wait(self, *, timeout_ms: int = 0) -> bool:
        if not self._jobs:
            return True
        # A close callback may delete this controller while waiting. The local
        # event loop must survive it long enough to unwind normally.
        loop = QEventLoop()
        timer = QTimer(loop)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        idle_connection = self.idle.connect(loop.quit)
        destroyed_connection = self.destroyed.connect(loop.quit)
        if timeout_ms > 0:
            timer.start(timeout_ms)
        try:
            # The caller explicitly chose to wait before closing the project.
            # Deliver results/teardown without a processEvents busy loop.
            loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            return not self._jobs
        finally:
            QObject.disconnect(idle_connection)
            QObject.disconnect(destroyed_connection)
            timer.stop()
            loop.deleteLater()

    def shutdown(self, *, timeout_ms: int = 5000) -> bool:
        self._closed = True
        stopped = self.cancel(timeout_ms=timeout_ms)
        if not stopped:
            logger.error("Media imports still stopping after shutdown: %s", self.job_ids)
        return stopped
