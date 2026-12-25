from __future__ import annotations

import threading
import time

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QPixmap

from runtime.qt_jobs import JobErrorCode, JobStatus, QtJobController


def test_qt_job_controller_runs_off_ui_thread(qtbot) -> None:
    controller = QtJobController()
    results = []
    ui_thread_id = threading.get_ident()
    controller.finished.connect(results.append)

    controller.start(
        "compute",
        lambda _request, _token: {"off_ui": threading.get_ident() != ui_thread_id},
    )
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    QCoreApplication.processEvents()

    assert results[0].status == JobStatus.SUCCEEDED
    assert results[0].value == {"off_ui": True}
    assert controller.is_running is False


def test_qt_job_controller_cancels_cooperative_job(qtbot) -> None:
    controller = QtJobController()
    results = []
    entered = threading.Event()
    controller.finished.connect(results.append)

    def execute(_request, token):
        entered.set()
        while True:
            token.checkpoint()
            time.sleep(0.001)

    controller.start("cancel", execute, timeout_seconds=5)
    assert entered.wait(timeout=2)
    assert controller.cancel("test cancellation") is True
    qtbot.waitUntil(lambda: bool(results), timeout=5000)

    assert results[0].status == JobStatus.CANCELLED
    assert results[0].error.code == JobErrorCode.CANCELLED
    assert results[0].error.message == "test cancellation"
    assert results[0].cancellation_latency_ms is not None
    assert results[0].cancellation_latency_ms >= 0.0


def test_qt_job_controller_rejects_overlap_and_deadline(qtbot) -> None:
    controller = QtJobController()
    results = []
    controller.finished.connect(results.append)

    def execute(_request, token):
        time.sleep(0.03)
        token.checkpoint()

    controller.start("deadline", execute, timeout_seconds=0.005)
    try:
        controller.start("overlap", lambda _request, _token: None)
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("Overlapping background job was accepted")
    qtbot.waitUntil(lambda: bool(results), timeout=5000)

    assert results[0].status == JobStatus.FAILED
    assert results[0].error.code == JobErrorCode.DEADLINE_EXCEEDED


def test_qt_job_controller_drops_stale_context_result(qtbot) -> None:
    context = {"revision": "r1"}
    controller = QtJobController(current_context_revision=lambda: context["revision"])
    results = []
    entered = threading.Event()
    release = threading.Event()
    controller.finished.connect(results.append)

    def execute(_request, _token):
        entered.set()
        release.wait(timeout=2)
        return "old value"

    controller.start("stale", execute, context_revision="r1")
    assert entered.wait(timeout=2)
    context["revision"] = "r2"
    release.set()
    qtbot.waitUntil(lambda: bool(results), timeout=5000)

    assert results[0].status == JobStatus.STALE
    assert results[0].value is None
    assert results[0].error.code == JobErrorCode.STALE_RESULT


def test_qt_job_controller_rejects_qpixmap_worker_result(qtbot) -> None:
    controller = QtJobController()
    results = []
    pixmap = QPixmap(2, 2)
    controller.finished.connect(results.append)

    controller.start("unsafe", lambda _request, _token: pixmap)
    qtbot.waitUntil(lambda: bool(results), timeout=5000)

    assert results[0].status == JobStatus.FAILED
    assert results[0].error.code == JobErrorCode.UNSAFE_RESULT
    assert "QImage" in results[0].error.message


def test_qt_job_controller_repeated_lifecycle_finishes_threads_before_results(
    qtbot,
) -> None:
    completed = []

    for index in range(25):
        controller = QtJobController()
        results = []
        controller.finished.connect(results.append)
        controller.start(
            f"cycle-{index}",
            lambda request, _token: request.generation,
        )
        qtbot.waitUntil(lambda: bool(results), timeout=5000)
        assert results[0].status is JobStatus.SUCCEEDED
        assert controller.is_running is False
        completed.append(results[0].value)
        controller.deleteLater()
        QCoreApplication.processEvents()

    assert completed == [1] * 25
