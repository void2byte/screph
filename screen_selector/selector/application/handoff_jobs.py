"""One bounded, lifecycle-owned queue for file/transport handoff work."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from PySide6.QtCore import QObject, QTimer
from runtime.qt_jobs import QtJobController
from runtime.qt_jobs import JobError, JobErrorCode, JobStatus
from dataclasses import replace
from runtime.qt_jobs import JobRequest, JobResult
import time
from uuid import uuid4


@dataclass
class _Work:
    owner: object
    execute: object
    finished: object
    current: object
    timeout: float


class HandoffJobs(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._queue = deque()
        self._active = None
        self._job = QtJobController(self)
        self._job.finished.connect(self._finished)
        self._guard = QTimer(self)
        self._guard.setInterval(50)
        self._guard.timeout.connect(self._check_current)

    def submit(self, owner, execute, finished, *, current=lambda: True, timeout=120):
        if len(self._queue) >= 32:
            raise ValueError("Too many pending code handoffs")
        self._queue.append(_Work(owner, execute, finished, current, timeout))
        self._start_next()

    def cancel_owner(self, owner):
        discarded = [work for work in self._queue if work.owner is owner]
        self._queue = deque(work for work in self._queue if work.owner is not owner)
        if self._active and self._active.owner is owner:
            self._job.cancel("Handoff owner changed project or closed")
        for work in discarded:
            self._discard(work)

    @staticmethod
    def _discard(work):
        request = JobRequest(str(uuid4()), "agent_handoff", 0, "", time.monotonic(), None)
        work.finished(JobResult(request, JobStatus.STALE,
            error=JobError(JobErrorCode.STALE_RESULT, "Handoff snapshot changed before dispatch")))

    def _check_current(self):
        if self._active and not self._active.current():
            self._job.cancel("Handoff snapshot is no longer current")

    def _start_next(self):
        if self._active is not None:
            return
        while self._queue:
            work = self._queue.popleft()
            if not work.current():
                self._discard(work)
                continue
            self._active = work
            self._guard.start()
            self._job.start("agent_handoff", work.execute, timeout_seconds=work.timeout)
            break

    def _finished(self, result):
        self._guard.stop()
        work, self._active = self._active, None
        try:
            if work is not None:
                if not work.current():
                    result = replace(result, status=JobStatus.STALE, value=None,
                                     error=JobError(JobErrorCode.STALE_RESULT, "Handoff snapshot changed"))
                work.finished(result)
        finally:
            self._start_next()


def handoff_jobs(window):
    jobs = getattr(window, "_agent_handoff_jobs", None)
    if jobs is None:
        jobs = HandoffJobs(window)
        window._agent_handoff_jobs = jobs
    return jobs
