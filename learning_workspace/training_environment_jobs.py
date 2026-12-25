"""Application-owned native jobs for ML runtime preparation."""
from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer

from ui_common.application_shutdown import application_shutdown_barrier


class TrainingRuntimeJobs(QObject):
    """Keep native jobs independent of a retiring Selector window."""

    def __init__(self, dialog):
        super().__init__(QCoreApplication.instance())
        self.dialog = dialog
        self.jobs: dict[QThread, QObject] = {}
        self._cancellations = {}
        self.closing = False
        self.barrier = application_shutdown_barrier()
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self.poll)
        dialog.destroyed.connect(self.owner_destroyed)

    def create_thread(self, worker, *, request_stop=None):
        if self.closing or self.barrier.quitting:
            raise RuntimeError("Training runtime preparation is shutting down")
        thread = QThread(self)
        self.barrier.retain(self, request_stop=self.shutdown,
                            is_stopped=lambda: not self.jobs)
        self.jobs[thread] = worker
        self._cancellations[thread] = request_stop
        thread.finished.connect(self.poll)
        self.timer.start()
        return thread

    def shutdown(self):
        if not self.closing:
            self.closing = True
            if self.dialog is not None:
                self.dialog._retire_for_shutdown()
        for thread, cancel in tuple(self._cancellations.items()):
            if cancel is not None:
                cancel()
            thread.quit()
        self.poll()

    def owner_destroyed(self):
        self.dialog = None
        self.shutdown()

    def poll(self):
        for thread in tuple(self.jobs):
            if thread.wait(0):
                self.jobs.pop(thread)
                self._cancellations.pop(thread)
                thread.deleteLater()
        if self.jobs:
            return
        self.timer.stop()
        self.barrier.forget(self)
        if self.closing:
            if self.dialog is not None:
                self.dialog.deleteLater()
            self.dialog = None
            self.deleteLater()
