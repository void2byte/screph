"""Run post-save computation off the GUI thread with bounded cancellation."""

from threading import Event
import logging
from time import perf_counter, process_time, thread_time

from PySide6.QtCore import (
    QObject,
    QRunnable,
    QThreadPool,
    Signal,
    QEventLoop,
    QCoreApplication,
    QThread,
    Qt,
)
from PySide6.QtWidgets import QApplication
from ui_common.job_progress import create_job_progress

from screen_selector.selector.persistence.project_job import (
    cancel_token,
    ProjectJobCancelled,
)

logger = logging.getLogger(__name__)


class _Signals(QObject):
    finished = Signal(object, object)


class _Job(QRunnable):
    def __init__(self, work, token):
        super().__init__()
        self.work, self.token = work, token
        self.duration_s = None
        self.cpu_s = None
        self.signals = _Signals()

    def run(self):
        started = perf_counter()
        started_cpu = thread_time()
        context = cancel_token.set(self.token)
        result, error = None, None
        try:
            result = self.work()
        except BaseException as exc:
            error = exc
        finally:
            cancel_token.reset(context)
            self.duration_s = perf_counter()-started
            self.cpu_s = thread_time()-started_cpu
            self.signals.finished.emit(result, error)


def run_project_job(work, *, label: str):
    application = QCoreApplication.instance()
    if (
        not isinstance(application, QApplication)
        or QThread.currentThread() != application.thread()
    ):
        return work()
    started = perf_counter()
    started_gui_cpu = thread_time()
    started_process_cpu = process_time()
    token = Event()
    dialog = create_job_progress(label, modal=True)
    loop = QEventLoop()
    outcome = []
    job = _Job(work, token)

    def finished(result, error):
        outcome.extend((result, error))
        loop.quit()

    job.signals.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
    dialog.canceled.connect(token.set)
    application.aboutToQuit.connect(token.set)
    dialog.show()
    QThreadPool.globalInstance().start(job)
    loop.exec()
    application.aboutToQuit.disconnect(token.set)
    dialog.close()
    dialog.deleteLater()
    logger.info("Project preparation timing: stage=%s worker_seconds=%.3f wall_seconds=%.3f "
                "worker_cpu_seconds=%.3f gui_cpu_seconds=%.3f process_cpu_seconds=%.3f success=%s",
                label, job.duration_s or 0., perf_counter()-started,
                job.cpu_s or 0., thread_time()-started_gui_cpu, process_time()-started_process_cpu,
                bool(outcome) and outcome[1] is None)
    if not outcome:
        token.set()
        raise ProjectJobCancelled("Application closed during project preparation")
    if outcome[1] is not None:
        raise outcome[1]
    return outcome[0]
