"""Background disk writer for action-sequence frames."""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtGui import QImage

from ..domain.image_output import prepare_image_for_output, save_new_capture_image

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class ActionFrameWriteJob:
    """Immutable image write request safe to process outside the UI thread."""

    path: str
    image: QImage
    image_format: str
    quality: int
    compression_level: int
    grayscale: bool
    channel: str
    strip_alpha: bool
    job_id: str = ""


@dataclass(frozen=True)
class ActionFrameWriteOutcome:
    """Final disk outcome for one accepted action-frame write job."""

    job_id: str
    path: str
    status: str
    error: str = ""


class ActionFrameDiskWriter:
    """Queue QImage writes so action-triggered capture does not block on encode."""

    def __init__(self, *, max_queue_size: int = 256) -> None:
        self._queue: queue.Queue[ActionFrameWriteJob] = queue.Queue(
            maxsize=max(1, int(max_queue_size))
        )
        self._thread: threading.Thread | None = None
        self._closed = False
        self._condition = threading.Condition()
        self._worker_running = False
        self._pending_jobs = 0
        self._stats_lock = threading.Lock()
        self._jobs_accepted = 0
        self._jobs_written = 0
        self._jobs_failed = 0
        self._jobs_dropped = 0
        self._queue_peak_size = 0
        self._last_error = ""
        self._outcomes: dict[str, ActionFrameWriteOutcome] = {}

    def start(self) -> None:
        with self._condition:
            self._start_locked()

    def _start_locked(self) -> None:
        if self._closed:
            raise RuntimeError("Cannot restart a closed action frame writer")
        if self._worker_running:
            return
        if self._pending_jobs:
            raise RuntimeError("Action frame writer stopped with pending jobs")
        self._thread = threading.Thread(
            target=self._run,
            name="screph-action-frame-writer",
            daemon=True,
        )
        self._worker_running = True
        try:
            self._thread.start()
        except BaseException:
            self._worker_running = False
            self._thread = None
            raise

    def enqueue(self, job: ActionFrameWriteJob) -> bool:
        if not isinstance(job, ActionFrameWriteJob):
            raise TypeError("Expected an ActionFrameWriteJob")
        with self._condition:
            if self._closed:
                self._mark_dropped("writer_closed")
                return False
            self._start_locked()
            try:
                self._queue.put_nowait(job)
            except queue.Full:
                self._mark_dropped("queue_full")
                return False
            self._pending_jobs += 1
            with self._stats_lock:
                self._jobs_accepted += 1
                self._queue_peak_size = max(self._queue_peak_size, self._queue.qsize())
        return True

    @staticmethod
    def _deadline(timeout: float) -> float:
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Writer timeout must be finite and non-negative")
        return time.monotonic() + timeout

    def flush(self, *, timeout: float = 30.0) -> None:
        deadline = self._deadline(timeout)
        with self._condition:
            while self._pending_jobs:
                if not self._worker_running:
                    raise RuntimeError("Action frame writer stopped with pending jobs")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out flushing action frame writes")
                self._condition.wait(remaining)

    def close(self, *, timeout: float = 30.0) -> None:
        deadline = self._deadline(timeout)
        with self._condition:
            # Reject producers before draining, including close-before-start.
            self._closed = True
            thread = self._thread
        if thread is None:
            return
        if thread is threading.current_thread():
            raise RuntimeError("Action frame writer cannot join its own thread")
        thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if thread.is_alive():
            # Preserve ownership so callers can retry close after a slow write.
            raise TimeoutError("Timed out closing action frame writer")
        with self._condition:
            if self._pending_jobs:
                raise RuntimeError("Action frame writer stopped with pending jobs")
            if self._thread is thread:
                self._thread = None

    def diagnostics(self) -> dict[str, Any]:
        with self._condition, self._stats_lock:
            return {
                "active": bool(self._thread and self._thread.is_alive()),
                "queue_size": self._queue.qsize(),
                "queue_peak_size": self._queue_peak_size,
                "jobs_accepted": self._jobs_accepted,
                "jobs_written": self._jobs_written,
                "jobs_failed": self._jobs_failed,
                "jobs_dropped": self._jobs_dropped,
                "last_error": self._last_error,
            }

    def outcomes(self) -> tuple[ActionFrameWriteOutcome, ...]:
        """Return immutable final outcomes for accepted jobs after ``flush``."""
        with self._stats_lock:
            return tuple(self._outcomes.values())

    def _run(self) -> None:
        try:
            while True:
                try:
                    item = self._queue.get(timeout=0.1)
                except queue.Empty:
                    with self._condition:
                        if self._closed and not self._pending_jobs:
                            return
                    continue
                try:
                    self._write_job(item)
                finally:
                    self._queue.task_done()
                    with self._condition:
                        self._pending_jobs -= 1
                        self._condition.notify_all()
        finally:
            with self._condition:
                self._worker_running = False
                self._condition.notify_all()

    def _write_job(self, job: ActionFrameWriteJob) -> None:
        outcome: ActionFrameWriteOutcome
        try:
            image = prepare_image_for_output(
                job.image,
                grayscale=job.grayscale,
                channel=job.channel,
                strip_alpha=job.strip_alpha,
            )
            Path(job.path).parent.mkdir(parents=True, exist_ok=True)
            save_new_capture_image(
                image, job.path, image_format=job.image_format,
                quality=job.quality, compression_level=job.compression_level,
            )
            with self._stats_lock:
                self._jobs_written += 1
                self._last_error = ""
                outcome = ActionFrameWriteOutcome(
                    job_id=job.job_id,
                    path=job.path,
                    status="written",
                )
                self._outcomes[job.job_id or job.path] = outcome
        except Exception as exc:
            logger.exception("Action frame background write failed")
            with self._stats_lock:
                self._jobs_failed += 1
                self._last_error = str(exc)
                outcome = ActionFrameWriteOutcome(
                    job_id=job.job_id,
                    path=job.path,
                    status="failed",
                    error=str(exc),
                )
                self._outcomes[job.job_id or job.path] = outcome

    def _mark_dropped(self, reason: str) -> None:
        with self._stats_lock:
            self._jobs_dropped += 1
            self._last_error = reason
