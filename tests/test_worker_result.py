"""A worker job's result reaches the GUI thread and its carrier is destroyed there.

PySide destroys a QObject that Python owns in the thread that drops its last
reference. A job's frame is released in its worker thread, so a signal object
that belonged to the job could be destroyed there, outside the thread it lives
in, while its queued signal was still on its way.
"""

import threading

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Slot

from screen_selector.selector.ui.canvas.project_map.layout import Item, Request
from screen_selector.selector.ui.canvas.project_map.layout_jobs import LayoutJobs
from ui_common.worker_result import WorkerResult


class _Receiver(QObject):
    def __init__(self):
        super().__init__()
        self.values, self.thread = None, None

    @Slot(object)
    def take(self, values):
        self.values, self.thread = values, threading.get_ident()


def test_result_is_delivered_and_destroyed_in_the_gui_thread_when_the_job_dies_in_its_worker(qtbot):
    gui = threading.get_ident()
    receiver = _Receiver()
    destroyed = []

    class Job(QRunnable):
        def __init__(self):
            super().__init__()
            self.result = WorkerResult(receiver.take)
            self.result.destroyed.connect(lambda *_: destroyed.append(threading.get_ident()),
                                          Qt.ConnectionType.DirectConnection)

        def run(self):
            self.result.deliver(7, "layout")

    QThreadPool.globalInstance().start(Job())  # nothing in the GUI thread keeps the job

    qtbot.waitUntil(lambda: bool(destroyed), timeout=5000)
    assert receiver.values == (7, "layout") and receiver.thread == gui
    assert destroyed == [gui]


def test_map_layout_jobs_leave_nothing_to_destroy_in_a_worker_thread(qtbot, monkeypatch):
    gui = threading.get_ident()
    threads = []
    created = WorkerResult.__init__

    def watched(self, slot):
        created(self, slot)
        self.destroyed.connect(lambda *_: threads.append(threading.get_ident()),
                               Qt.ConnectionType.DirectConnection)

    monkeypatch.setattr(WorkerResult, "__init__", watched)
    jobs = LayoutJobs(None)
    published = []
    jobs.ready.connect(lambda epoch, result, elapsed: published.append(epoch))
    items = (Item("hub", "clip"), *(Item(("frame", n), "frame", size=(1.0, 0.56)) for n in range(6)))
    request = Request(items, tuple((0, n + 1) for n in range(6)), 0, {}, "clouds")

    for _ in range(25):
        epoch = jobs.request(request)
        qtbot.waitUntil(lambda: bool(published) and published[-1] == epoch, timeout=5000)

    qtbot.waitUntil(lambda: len(threads) == 25, timeout=5000)
    assert set(threads) == {gui}
