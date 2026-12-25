"""Qt orchestration for cancellable Capture source fingerprint jobs."""

from __future__ import annotations

from threading import Event, Lock

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from runtime.qt_jobs import JobCancelled, JobResult, JobStatus, QtJobController
from .temporal_source_service import SourceFingerprintJob
from ..domain.source_fingerprint import FingerprintCancelledError


class _ProgressBuffer:
    """Coalesce byte progress without touching Qt objects from the worker."""

    def __init__(self):
        self._lock = Lock()
        self._latest: tuple[int, int] | None = None

    def update(self, done: int, total: int):
        with self._lock:
            self._latest = done, total

    def take(self) -> tuple[int, int] | None:
        with self._lock:
            latest, self._latest = self._latest, None
            return latest


class SourceFingerprintController(QObject):
    started = Signal()
    progress = Signal(object, object)  # Byte counts may exceed a Qt 32-bit int.
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._on_finished)
        self._cancelled = Event()
        self.destroyed.connect(self._cancelled.set)
        self._progress: _ProgressBuffer | None = None
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(100)
        self._progress_timer.timeout.connect(self._emit_progress)
        self._closed = False

    @property
    def is_running(self) -> bool:
        return self._jobs.is_running or self._progress is not None

    def start(self, source) -> None:
        if self._closed:
            raise RuntimeError("Source fingerprint controller is closed.")
        if self.is_running:
            raise RuntimeError("A source fingerprint job is already running.")
        self._cancelled.clear()
        job = SourceFingerprintJob(source, cancelled=self._cancelled)
        progress = _ProgressBuffer()
        self._progress = progress

        def execute(_request, token):
            def report(done, total):
                token.checkpoint()
                progress.update(done, total)

            try:
                return job.run(report)
            except FingerprintCancelledError as exc:
                raise JobCancelled(str(exc)) from exc

        try:
            self._jobs.start("capture.source_fingerprint", execute)
        except Exception:
            self._progress = None
            raise
        self._progress_timer.start()
        self.started.emit()

    def cancel(self) -> None:
        if not self.is_running:
            raise RuntimeError("No source fingerprint job is active.")
        self._cancelled.set()
        self._jobs.cancel("Source fingerprint cancelled.")

    @Slot()
    def shutdown(self) -> None:
        self._closed = True
        self._cancelled.set()
        self._progress_timer.stop()
        self._jobs.shutdown()

    @Slot()
    def _emit_progress(self) -> None:
        if self._closed or self._progress is None:
            return
        progress = self._progress.take()
        if progress is not None:
            self.progress.emit(*progress)

    @Slot(object)
    def _on_finished(self, result: JobResult) -> None:
        self._progress_timer.stop()
        self._emit_progress()
        self._progress = None
        if self._closed:
            return
        if result.status is JobStatus.CANCELLED or self._cancelled.is_set():
            self.cancelled.emit()
        elif result.status is JobStatus.SUCCEEDED:
            self.finished.emit(result.value)
        else:
            error = result.error
            self.failed.emit(
                f"{error.exception_type}: {error.message}" if error and error.exception_type
                else error.message if error else "Source fingerprint failed."
            )


__all__ = ["SourceFingerprintController"]
