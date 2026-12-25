"""Qt ownership for pure video cut batches."""

from __future__ import annotations

import threading
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from runtime.qt_jobs import JobResult, JobStatus, QtJobController
from .video_cut_editor import VideoCutBatchItem, VideoCutBatchResult, cut_video_batch


class _BatchProgress:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.latest: dict | None = None

    def update(self, payload: dict) -> None:
        with self.lock:
            self.latest = payload

    def take(self) -> dict | None:
        with self.lock:
            latest, self.latest = self.latest, None
        return latest


class VideoCutBatchJobController(QObject):
    progress_changed = Signal(object)
    finished = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._closed = False
        self._lifetime_cancel = threading.Event()
        lifetime_cancel = self._lifetime_cancel
        self.destroyed.connect(lambda *_: lifetime_cancel.set())
        self._cancel = threading.Event()
        self._progress = _BatchProgress()
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._on_finished)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._drain_progress)

    @property
    def is_running(self) -> bool:
        return self._jobs.is_running

    def start(self, items: tuple[VideoCutBatchItem, ...]) -> None:
        if self._closed or self.is_running:
            raise RuntimeError("Video cut controller is closed or busy")
        if not items:
            raise ValueError("Video cut batch is empty")
        items = tuple(items)
        self._cancel = cancel = threading.Event()
        progress = self._progress
        progress.take()
        lifetime_cancel = self._lifetime_cancel

        def execute(_request, token):
            return cut_video_batch(
                items, progress_callback=progress.update,
                cancel_check=lambda: cancel.is_set() or lifetime_cancel.is_set() or token.is_cancelled,
            )

        self._jobs.start("capture.video_cut", execute)
        self._timer.start()

    def cancel(self) -> bool:
        if not self.is_running:
            return False
        self._cancel.set()
        return True

    def cleanup(self) -> None:
        self._closed = True
        self._lifetime_cancel.set()
        self._timer.stop()
        self.cancel()

    @Slot()
    def _drain_progress(self) -> None:
        payload = self._progress.take()
        if payload is not None and not self._closed:
            self.progress_changed.emit(payload)

    @Slot(object)
    def _on_finished(self, result: JobResult) -> None:
        self._timer.stop()
        self._drain_progress()
        if self._closed:
            return
        if result.ok and isinstance(result.value, VideoCutBatchResult):
            batch_result = result.value
        else:
            batch_result = VideoCutBatchResult(
                False, error_message=result.error.message if result.error else "Missing video cut result",
                cancelled=result.status == JobStatus.CANCELLED,
            )
        if self._cancel.is_set() and not batch_result.cancelled:
            batch_result = VideoCutBatchResult(
                False, batch_result.items, "Video cut was cancelled", cancelled=True,
            )
        self.finished.emit(batch_result)
