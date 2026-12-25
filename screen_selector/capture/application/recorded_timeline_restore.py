"""Worker verification and first-frame decode before recorded timeline commit."""
from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QImage

from ..domain.recorded_timeline_persistence import verify_recorded_files

_RUNNING = set()


class _RestoreThread(QThread):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.image = None
        self.error = ""

    def run(self):
        try:
            def checkpoint():
                if self.isInterruptionRequested():
                    raise RuntimeError("Recorded timeline restore cancelled")
            verify_recorded_files(self.state.recorded, checkpoint=checkpoint)
            checkpoint()
            self.image = QImage(self.state.recorded["frames"][self.state.current_frame]["path"])
            if self.image.isNull():
                raise ValueError("Saved captured frame cannot be decoded")
        except Exception as exc:
            self.error = str(exc)

    @Slot()
    def dispose(self):
        _RUNNING.discard(self)
        self.deleteLater()


class RecordedTimelineRestore(QObject):
    finished = Signal(object, object, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.thread = None

    @property
    def pending(self):
        return self.thread is not None

    def start(self, state):
        if self.pending:
            raise RuntimeError("Recorded timeline restore is already pending")
        thread = _RestoreThread(state)
        self.thread = thread
        _RUNNING.add(thread)
        thread.finished.connect(self._finished)
        thread.finished.connect(thread.dispose)
        self.destroyed.connect(thread.requestInterruption)
        thread.start()

    @Slot()
    def _finished(self):
        thread = self.sender()
        if thread is self.thread:
            self.thread = None
            self.finished.emit(thread.state, thread.image, thread.error)

    def cancel(self):
        if self.thread is not None:
            self.thread.requestInterruption()
            self.thread = None
