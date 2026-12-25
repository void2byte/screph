import threading
from PySide6.QtWidgets import QWidget
from runtime.qt_jobs import JobStatus
from screen_selector.selector.application.handoff_jobs import HandoffJobs


def test_stale_and_cancelled_queued_work_finishes_once_and_releases_queue(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    jobs = HandoffJobs(window)
    gate = threading.Event()
    first, obsolete, discarded, last = object(), object(), object(), object()
    current = [True]
    executed, completed = [], []
    def execute(request, token):
        assert gate.wait(4)
        token.checkpoint()
        return 1
    try:
        jobs.submit(first, execute, lambda result: completed.append((first, result.status)))
        for owner in (obsolete, discarded, last):
            jobs.submit(owner, lambda request, token, owner=owner: executed.append(owner),
                lambda result, owner=owner: completed.append((owner, result.status)),
                current=(lambda: current[0]) if owner is obsolete else (lambda: True))
        current[0] = False
        jobs.cancel_owner(discarded)
    finally:
        gate.set()
    qtbot.waitUntil(lambda: len(completed) == 4, timeout=6000)
    assert executed == [last]
    assert dict(completed)[obsolete] == dict(completed)[discarded] == JobStatus.STALE
    assert jobs._active is None
