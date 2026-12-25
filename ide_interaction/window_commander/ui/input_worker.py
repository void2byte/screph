"""Application-owned bounded input jobs; widgets do not own running threads."""

import threading

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QApplication

from ..core.input_contract import InputOutcome, InputStatus


class _ResultSignal(QObject):
    ready = Signal(object)


class _InputJob(QRunnable):
    def __init__(self, manager, request, cancel, signal):
        super().__init__()
        self.manager, self.request, self.cancel, self.signal = (
            manager,
            request,
            cancel,
            signal,
        )
        self._lock = threading.Lock()
        self._closing = self._done = False

    def close(self):
        self.cancel.set()
        with self._lock:
            self._closing = True
            if self._done:
                self.manager.native.unbind(self.request.target)

    def run(self):
        try:
            outcome = self.manager.execute(self.request, self.cancel)
        except Exception:
            outcome = InputOutcome(InputStatus.FAILED)
        with self._lock:
            if self._closing:
                self.manager.native.unbind(self.request.target)
            self._done = True
        self.signal.ready.emit(outcome)


class WindowInputController(QObject):
    finished = Signal(object)

    def __init__(self, manager, owner):
        app = QApplication.instance()
        super().__init__(app)
        self.manager, self.job, self.cancel_event = manager, None, None
        self.closing = False
        self.result_signal = _ResultSignal(self)
        self.result_signal.ready.connect(self._finished)
        owner.destroyed.connect(self.shutdown)
        app.aboutToQuit.connect(self.shutdown)

    def start(self, request):
        if self.job is not None or self.closing:
            return False
        self.cancel_event = threading.Event()
        self.job = _InputJob(
            self.manager, request, self.cancel_event, self.result_signal
        )
        QThreadPool.globalInstance().start(self.job)
        return True

    def cancel(self):
        if self.cancel_event is not None:
            self.cancel_event.set()

    @Slot()
    def shutdown(self):
        self.closing = True
        if self.job is not None:
            self.job.close()
        if self.job is None:
            self.manager.clear_window_info()
            self.deleteLater()

    @Slot(object)
    def _finished(self, outcome):
        self.job = self.cancel_event = None
        if self.closing:
            self.manager.clear_window_info()
            self.deleteLater()
        else:
            self.finished.emit(outcome)
