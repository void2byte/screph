from pathlib import Path
import threading
from types import SimpleNamespace

import pytest
import shiboken6

from runtime.qt_jobs import _ACTIVE_JOBS
from screen_selector.capture.application.video_cut_editor import (
    VideoCutBatchItem, VideoCutEditor, VideoCutRange, VideoCutRequest, VideoCutResult,
)
from screen_selector.capture.application.video_cut_jobs import VideoCutBatchJobController
from screen_selector.capture.controller import ScreenCaptureController


@pytest.mark.parametrize("action", ["cancel", "cleanup", "destroy"])
def test_cut_batch_retains_its_thread_and_suppresses_late_results(qtbot, monkeypatch, action):
    entered, release = threading.Event(), threading.Event()
    gui_thread = threading.get_ident()

    def cut(_editor, request, *, progress_callback, cancel_check):
        entered.set()
        assert release.wait(5)
        assert cancel_check()
        return VideoCutResult(request.output_path, None, (), (), 1, 1)

    monkeypatch.setattr(VideoCutEditor, "cut_video", cut)
    jobs = VideoCutBatchJobController()
    received = []
    jobs.finished.connect(lambda result: received.append((result, threading.get_ident())))
    items = (VideoCutBatchItem("source", "source.mp4", VideoCutRequest(
        Path("source.mp4"), Path("cut.mp4"), (VideoCutRange(0, 0),), frame_count=2,
    )),)
    thread = None
    try:
        jobs.start(items)
        thread = jobs._jobs._thread
        qtbot.waitUntil(entered.is_set)
        if action == "cancel":
            assert jobs.cancel()
            with pytest.raises(RuntimeError, match="busy"):
                jobs.start(items)
        elif action == "cleanup":
            jobs.cleanup()
            with pytest.raises(RuntimeError, match="closed"):
                jobs.start(items)
        else:
            shiboken6.delete(jobs)
        assert thread in _ACTIVE_JOBS
    finally:
        release.set()
        qtbot.waitUntil(lambda: thread not in _ACTIVE_JOBS, timeout=5000)
        if shiboken6.isValid(jobs):
            jobs.cleanup()
    if action == "cancel":
        assert len(received) == 1
        result, delivery_thread = received[0]
        assert result.cancelled and not result.success
        assert delivery_thread == gui_thread
    else:
        assert not received


@pytest.mark.parametrize("changed", ["timeline_id", "timeline_revision", "pending_import"])
def test_cut_result_does_not_replace_a_changed_timeline(changed):
    errors = []
    context = SimpleNamespace(timeline_id="original", timeline_revision=4)
    frames = SimpleNamespace(timeline_id="original", timeline_revision=4)
    if changed == "timeline_id":
        frames.timeline_id = "different"
    elif changed == "timeline_revision":
        frames.timeline_revision = 5
    controller = SimpleNamespace(
        model=SimpleNamespace(frame_manager=frames),
        source_controller=SimpleNamespace(is_media_update_pending=changed == "pending_import"),
        _on_error=errors.append, tr=lambda text: text,
    )
    assert not ScreenCaptureController._apply_video_cut_results(controller, context, object())
    assert len(errors) == 1
    assert "Таймлайн изменился" in errors[0]
