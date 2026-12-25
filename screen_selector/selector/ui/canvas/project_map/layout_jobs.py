"""Map layout off the GUI thread. Only the newest request may publish."""

from __future__ import annotations

from concurrent.futures import CancelledError
import logging
from threading import Event
from time import perf_counter

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from ui_common.worker_result import WorkerResult

from .layout import Request, layout

logger = logging.getLogger(__name__)


class _Job(QRunnable):
    def __init__(self, epoch: int, request: Request, deliver):
        super().__init__()
        self.epoch, self.request = epoch, request
        self.cancelled = Event()
        self.result = WorkerResult(deliver)

    def check(self):
        if self.cancelled.is_set():
            raise CancelledError()

    def run(self):
        started = perf_counter()
        result = None
        try:
            result = layout(self.request, self.check)
        except CancelledError:
            pass
        except Exception:
            logger.exception("Canvas map layout failed")
        self.result.deliver(self.epoch, result, (perf_counter() - started) * 1000)


class LayoutJobs(QObject):
    """One running and one replaceable pending layout; a newer request cancels the older."""

    ready = Signal(int, object, float)

    def __init__(self, parent):
        super().__init__(parent)
        self._epoch = 0
        self._running: _Job | None = None
        self._pending: Request | None = None

    @property
    def epoch(self) -> int:
        return self._epoch

    def request(self, request: Request) -> int:
        self._epoch += 1
        if self._running is not None:
            self._running.cancelled.set()
            self._pending = request
        else:
            self._start(request)
        return self._epoch

    def cancel(self):
        self._epoch += 1
        self._pending = None
        if self._running is not None:
            self._running.cancelled.set()

    def _start(self, request: Request):
        self._running = job = _Job(self._epoch, request, self._complete)
        QThreadPool.globalInstance().start(job, -1)

    @Slot(object)
    def _complete(self, values):
        epoch, result, elapsed = values
        self._running = None
        if self._pending is not None:
            pending, self._pending = self._pending, None
            self._start(pending)
            return
        if epoch == self._epoch and result is not None:
            self.ready.emit(epoch, result, elapsed)
