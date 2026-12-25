"""Worker content proof of relocated timeline sources before explicit recovery."""

from PySide6.QtCore import QObject, QThread, Signal, Slot

from ..domain.project_timeline_recovery import verify_relocated_content
from ..domain.source_fingerprint import FingerprintCancelledError

_RUNNING = set()


class _VerificationThread(QThread):
    def __init__(self, plan):
        super().__init__()
        self.plan = plan
        self.mismatches = ()
        self.error = ""

    def run(self):
        try:
            self.mismatches = verify_relocated_content(
                self.plan, is_cancelled=self.isInterruptionRequested,
            )
        except FingerprintCancelledError:
            self.error = "cancelled"
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__

    @Slot()
    def dispose(self):
        _RUNNING.discard(self)
        self.deleteLater()


class TimelineRecoveryVerification(QObject):
    """Run one verification at a time; report plan, mismatched paths and error."""

    finished = Signal(object, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None

    @property
    def pending(self) -> bool:
        return self.thread is not None

    def start(self, plan) -> None:
        if self.pending:
            raise RuntimeError("Timeline recovery verification is already pending")
        thread = _VerificationThread(plan)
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
            self.finished.emit(thread.plan, tuple(thread.mismatches), thread.error)

    def cancel(self) -> None:
        if self.thread is not None:
            self.thread.requestInterruption()
            self.thread = None
