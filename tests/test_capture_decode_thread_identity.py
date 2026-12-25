from __future__ import annotations

from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QThread, Signal, Slot
from shiboken6 import isValid

from screen_selector.capture.application.source_controller import SourceController
from screen_selector.capture.application import video_frame_scheduler as scheduler_module
from screen_selector.capture.domain.frame_manager import FrameManager


class _Settings(QObject):
    fps_changed = Signal(int)
    source_settings_changed = Signal(object)
    fps = 10
    source_settings = SimpleNamespace(source_type="screen", source_last_directory="")


class _GateThread(QThread):
    def __init__(self, parent):
        super().__init__(parent)
        self.entered = Event()
        self.release = Event()

    def run(self):
        self.entered.set()
        self.release.wait(5)


class _CompletionObserver(QObject):
    finished = False

    @Slot()
    def completed(self):
        self.finished = True


class _GateDecodeWorker(QObject):
    finished = Signal(object)
    closed_threads: list[QThread] = []

    def __init__(self):
        super().__init__()
        self.entered = Event()
        self.release = Event()

    @Slot(object)
    def decode(self, _request: object) -> None:
        self.entered.set()
        self.release.wait(5)

    @Slot()
    def close_session(self) -> None:
        self.closed_threads.append(QThread.currentThread())


@pytest.mark.parametrize("lane", ["preview", "prefetch"])
@pytest.mark.parametrize("replace_thread", [True, False])
def test_finished_signal_only_retires_its_own_decode_thread(qtbot, lane, replace_thread):
    settings = _Settings()
    manager = FrameManager()
    controller = SourceController(manager, settings)
    scheduler = controller.video_scheduler
    prefix = "_video_decode" if lane == "preview" else "_video_prefetch_decode"
    callback = (
        scheduler._on_video_decode_thread_finished if lane == "preview"
        else scheduler._on_video_prefetch_decode_thread_finished
    )
    old = _GateThread(None)
    observer = _CompletionObserver()
    old.finished.connect(callback)
    old.finished.connect(observer.completed)
    setattr(scheduler, prefix + "_thread", old)
    try:
        old.start()
        qtbot.waitUntil(old.entered.is_set)
        old.release.set()
        assert old.wait(1000)  # The completion slot is queued in the blocked GUI thread.
        current = QThread() if replace_thread else old
        setattr(scheduler, prefix + "_thread", current)
        setattr(scheduler, prefix + "_active_job_id", 42)
        request = {"request_id": 7, "global_frame_index": 0}
        setattr(scheduler, prefix + "_active_request", request)
        qtbot.waitUntil(lambda: observer.finished)
        if replace_thread:
            assert getattr(scheduler, prefix + "_thread") is current
            assert getattr(scheduler, prefix + "_active_job_id") == 42
            assert getattr(scheduler, prefix + "_active_request") is request
        else:
            assert getattr(scheduler, prefix + "_thread") is None
            assert getattr(scheduler, prefix + "_active_job_id") is None
            assert getattr(scheduler, prefix + "_active_request") is None
    finally:
        old.release.set()
        assert old.wait(1000)
        controller.cleanup()
        controller.deleteLater()
        manager.deleteLater()
        settings.deleteLater()
        observer.deleteLater()


@pytest.mark.parametrize("finished_before_detach", [True, False])
def test_detached_decode_job_is_released_when_thread_finishes(qtbot, finished_before_detach):
    parent = QObject()
    thread = _GateThread(parent)
    worker = QObject()
    job = (thread, worker)
    try:
        thread.start()
        qtbot.waitUntil(thread.entered.is_set)
        if finished_before_detach:
            thread.release.set()
            assert thread.wait(1000)
        scheduler_module._detach_running_job(thread, worker)
        assert thread.parent() is None
        if finished_before_detach:
            assert job not in scheduler_module._DETACHED_CLEANUP_JOBS
        else:
            assert job in scheduler_module._DETACHED_CLEANUP_JOBS
            thread.release.set()
            qtbot.waitUntil(lambda: job not in scheduler_module._DETACHED_CLEANUP_JOBS)
    finally:
        thread.release.set()
        assert thread.wait(1000)
        if job in scheduler_module._DETACHED_CLEANUP_JOBS:
            scheduler_module._DETACHED_CLEANUP_JOBS.remove(job)
        thread.deleteLater()
        worker.deleteLater()
        parent.deleteLater()


def test_deleting_scheduler_stops_actual_blocked_decode_lane(monkeypatch, qtbot):
    """Destroyed scheduler interrupts its retained native decoder and lets it exit."""
    _GateDecodeWorker.closed_threads.clear()
    monkeypatch.setattr(scheduler_module, "VideoFrameDecodeWorker", _GateDecodeWorker)
    manager = FrameManager()
    scheduler = scheduler_module.VideoFrameScheduler(manager, lambda: "auto")
    assert scheduler._ensure_video_decode_worker()
    thread = scheduler._video_decode_thread
    worker = scheduler._video_decode_worker
    assert thread is not None
    assert isinstance(worker, _GateDecodeWorker)
    job = (thread, worker)
    try:
        scheduler._video_decode_requested.emit({"job_id": 1})
        qtbot.waitUntil(worker.entered.is_set)
        scheduler.deleteLater()
        qtbot.waitUntil(lambda: not isValid(scheduler))
        assert thread.isRunning()
        assert job in scheduler_module._LIVE_VIDEO_DECODE_JOBS
        worker.release.set()
        qtbot.waitUntil(lambda: job not in scheduler_module._LIVE_VIDEO_DECODE_JOBS)
        assert _GateDecodeWorker.closed_threads == [thread]
    finally:
        worker.release.set()
        if isValid(thread):
            assert thread.wait(1000)
            thread.deleteLater()
        manager.deleteLater()
