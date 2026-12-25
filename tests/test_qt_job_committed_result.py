"""Committed owner receipts survive cancellation without granting stale UI authority."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QPixmap

import runtime.qt_jobs as jobs
from runtime.qt_jobs import (
    CancellationToken, CommittedJobValue, JobErrorCode, JobRequest,
    JobStatus, QtJobController, _JobThread,
)


@pytest.mark.parametrize("changed", [False, True])
def test_late_cancel_keeps_committed_receipt_and_checks_context(qtbot, changed):
    context = {"revision": "A"}
    controller = QtJobController(current_context_revision=lambda: context["revision"])
    effects, results = [], []
    committed, release = threading.Event(), threading.Event()
    receipt = {"destination": "project-A", "revision": 3}
    controller.finished.connect(results.append)

    def execute(_request, _token):
        effects.append(receipt)
        committed.set()
        assert release.wait(3)
        return CommittedJobValue(receipt)

    controller.start("publish", execute, context_revision="A")
    try:
        assert committed.wait(2)
        if changed:
            context["revision"] = "B"
        assert controller.cancel()
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    result = results[0]
    assert effects == [receipt] and result.value is receipt and result.committed
    assert result.status is (JobStatus.STALE if changed else JobStatus.SUCCEEDED)
    assert result.ok is not changed
    assert not controller.is_running


def _request(*, deadline=None):
    return JobRequest("id", "publish", 1, "A", 0, deadline)


def test_deadline_after_commit_does_not_erase_receipt(qapp, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(jobs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    request = _request(deadline=5.0)
    receipt = {"published": True}

    def execute(_request, _token):
        clock[0] = 6.0
        return CommittedJobValue(receipt)

    worker = _JobThread(request, CancellationToken(request), execute)
    worker.run()
    assert worker.result.status is JobStatus.SUCCEEDED
    assert worker.result.value is receipt and worker.result.committed


def test_cancellation_before_dispatch_still_prevents_effect(qapp):
    request = _request()
    token = CancellationToken(request)
    token.cancel()
    effects = []

    def execute(_request, _token):
        effects.append(True)
        return CommittedJobValue("receipt")

    worker = _JobThread(request, token, execute)
    worker.run()
    assert effects == [] and worker.result.status is JobStatus.CANCELLED
    assert worker.result.value is None and not worker.result.committed


def test_uncommitted_value_still_obeys_post_execute_cancellation(qapp):
    request = _request()
    token = CancellationToken(request)

    def execute(_request, token):
        token.cancel()
        return "unpublished preview"

    worker = _JobThread(request, token, execute)
    worker.run()
    assert worker.result.status is JobStatus.CANCELLED
    assert worker.result.value is None and not worker.result.committed


def test_committed_marker_does_not_allow_gui_object_transfer(qtbot):
    controller = QtJobController()
    results = []
    pixmap = QPixmap(2, 2)
    controller.finished.connect(results.append)
    controller.start("unsafe", lambda _request, _token: CommittedJobValue(pixmap))
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    result = results[0]
    assert result.status is JobStatus.FAILED and result.committed
    assert result.error.code is JobErrorCode.UNSAFE_RESULT and result.value is None


def test_failed_context_observation_retains_receipt_without_ui_authority(qtbot):
    def current_revision():
        raise RuntimeError("document owner unavailable")

    controller = QtJobController(current_context_revision=current_revision)
    results = []
    receipt = {"published": "project-A"}
    controller.finished.connect(results.append)
    controller.start("publish", lambda _request, _token: CommittedJobValue(receipt), context_revision="A")
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    result = results[0]
    assert result.status is JobStatus.STALE and not result.ok
    assert result.committed and result.value is receipt
    assert not controller.is_running
