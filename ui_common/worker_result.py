"""Results and signals of worker-thread jobs, destroyed in the GUI thread."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal, Slot
from shiboken6 import isValid


class WorkerResult(QObject):
    """Carries the result of one ``QRunnable`` to a slot in the GUI thread.

    A QObject that Python owns is destroyed by whichever thread drops its last
    reference, and a job's own frame is released in its worker thread. A signal
    object that belonged to the job was therefore sometimes destroyed there,
    outside the thread it lives in, while its signal was still on its way
    (measured on the project map: 1 layout job in 52). The application owns this
    object instead, and it deletes itself in the GUI thread once the result has
    been delivered. Create it in the GUI thread, with the job.
    """

    _delivered = Signal(object)

    def __init__(self, slot):
        super().__init__(QCoreApplication.instance())
        self._delivered.connect(slot, Qt.ConnectionType.QueuedConnection)
        self._delivered.connect(self._release, Qt.ConnectionType.QueuedConnection)

    def deliver(self, *values) -> None:
        """Hand the values to the slot as one tuple. Called once, from the worker thread."""
        if isValid(self):
            self._delivered.emit(values)

    @Slot(object)
    def _release(self, _values) -> None:
        self.deleteLater()


class WorkerSignals(QObject):
    """Base for the signals of a job that reports more than one result.

    The application owns the object for the reason given in ``WorkerResult``.
    Create it in the GUI thread, with the job; the job calls ``release()`` after
    its last signal, on every way out of ``run()``.
    """

    def __init__(self):
        super().__init__(QCoreApplication.instance())

    def release(self) -> None:
        """Delete the object in the GUI thread, after the signals already sent.

        Called from the worker thread: ``deleteLater()`` is thread-safe.
        """
        if isValid(self):
            self.deleteLater()
