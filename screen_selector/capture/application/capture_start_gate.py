"""GUI-thread readiness gate shared by timed and action-triggered recording."""

from PySide6.QtCore import QObject, QTimer, Slot


class CaptureStartGate(QObject):
    """Poll a nonblocking preparation contract before committing a session."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._operation = None
        self._timer = QTimer(self)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self._poll)

    def start(self, prepare, commit, fail) -> None:
        self.cancel()
        self._operation = (prepare, commit, fail)
        self._timer.start()
        self._poll()

    def cancel(self) -> None:
        self._timer.stop()
        self._operation = None

    @Slot()
    def _poll(self) -> None:
        operation = self._operation
        if operation is None:
            return
        prepare, commit, fail = operation
        try:
            ready = prepare()
        except Exception as exc:
            if self._operation is not operation:
                return
            self.cancel()
            fail(exc)
            return
        if self._operation is not operation or not ready:
            return
        self.cancel()
        try:
            commit()
        except Exception as exc:
            fail(exc)
