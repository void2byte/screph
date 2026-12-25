"""GUI-owned refresh coordinator; network workers never own or access Qt objects."""

from __future__ import annotations

from queue import Empty, Queue
from threading import Thread

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from .refresh import RefreshCancellation, refresh_documentation_from_remote


def _fetch(queue, cancellation, force):
    queue.put(refresh_documentation_from_remote(force=force, cancellation=cancellation))


class DocumentationRefreshService(QObject):
    changed = Signal()
    result_ready = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = False
        self.last_result = None
        self._closed = False
        self._thread = None
        self._cancellation = RefreshCancellation()
        self._queue = Queue()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._collect)

    def start(self, *, force=False):
        if self.running or self._closed:
            return
        self.running = True
        self._cancellation = RefreshCancellation()
        self._queue = Queue()
        # A blocked OS resolver/request may outlive cancellation. This daemon has
        # only plain Python data and cannot touch deleted Qt objects or publish
        # a cache after shutdown cancels the shared publication lock.
        self._thread = Thread(
            target=_fetch,
            args=(self._queue, self._cancellation, force),
            name="documentation-refresh",
            daemon=True,
        )
        self._thread.start()
        self._timer.start()
        self.changed.emit()

    def _collect(self):
        try:
            result = self._queue.get_nowait()
        except Empty:
            return
        self._timer.stop()
        self.running = False
        self.last_result = result
        self.result_ready.emit(result)
        self.changed.emit()

    def shutdown(self):
        self._closed = True
        self._timer.stop()
        self._cancellation.cancel()
        if self._thread is not None:
            self._thread.join(timeout=0.2)
        self.running = False


def get_documentation_service() -> DocumentationRefreshService:
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Documentation refresh requires QApplication")
    service = getattr(app, "_documentation_service", None)
    if service is None:
        service = DocumentationRefreshService(app)
        app._documentation_service = service
        app.aboutToQuit.connect(service.shutdown)
    return service
