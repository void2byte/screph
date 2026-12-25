"""One immutable filesystem job; closing Qt never joins a stalled filesystem."""

from threading import Lock, Thread

from PySide6.QtCore import QObject, Qt, Signal, Slot


class _CallbackState:
    def __init__(self):
        self.lock = Lock()
        self.closed = False

    def close(self, *_):
        with self.lock:
            self.closed = True


def _run(state, emit, token, operation):
    try:
        result = operation()
    except Exception:
        # The UI reports a failed operation; no paths/content enter diagnostics.
        result = None
    with state.lock:
        if not state.closed:
            emit(token, result)


class MediaIO(QObject):
    finished = Signal(int, object)
    _delivered = Signal(int, object)

    def __init__(self, parent):
        super().__init__(parent)
        self._state = _CallbackState()
        self.busy = False
        # Plain state closes before Qt destroys this object's signals/children.
        self.destroyed.connect(self._state.close)
        self._delivered.connect(self._receive, Qt.ConnectionType.QueuedConnection)

    def submit(self, token, operation):
        if self.busy or self._state.closed:
            raise ValueError("A media filesystem operation is already pending")
        self.busy = True
        try:
            Thread(target=_run, args=(self._state, self._delivered.emit, token, operation),
                   name="feedback-media-io", daemon=True).start()
        except (RuntimeError, OSError):
            self._delivered.emit(token, None)

    @Slot(int, object)
    def _receive(self, token, result):
        self.busy = False
        if not self._state.closed:
            self.finished.emit(token, result)

    def close(self):
        # A started atomic write may finish with already-approved pixels. It
        # cannot append to a draft or touch widgets after callback cancellation.
        self._state.close()
