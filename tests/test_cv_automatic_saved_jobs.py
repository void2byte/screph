from dataclasses import replace
import threading

import pytest

from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
from test_cv_apply_jobs import _Panel, _request
from test_selector_presentation_processing_scheduler import _owner


@pytest.fixture(params=["panel", "shared"])
def saved_jobs(request, monkeypatch, qtbot):
    from screen_selector.cv.async_ops import integration, scheduler as scheduler_module

    entered, release = threading.Event(), threading.Event()
    panel = _Panel()
    qtbot.addWidget(panel)
    results = []
    actual_worker = integration.execute_cv_apply_request

    def execute(job_request, token, cv_request):
        entered.set()
        release.wait(timeout=3)
        token.checkpoint()
        return actual_worker(job_request, token, cv_request)

    if request.param == "panel":
        monkeypatch.setattr(integration, "execute_cv_apply_request", execute)
        owner = panel._cv_apply_jobs
        submit = lambda cv_request: owner.submit(cv_request, results.append)
        cancel = owner.cancel
    else:
        monkeypatch.setattr(scheduler_module, "execute_cv_apply_request", execute)
        owner = CVExecutionScheduler()
        submit = lambda cv_request: owner.submit(
            _owner("main-roi", max(1, cv_request.automatic_revision)), cv_request, results.append,
            current_revision=lambda: panel.revision,
        )
        cancel = lambda: owner.cancel_owner("main-roi")
    yield panel, submit, cancel, entered, release, results
    release.set()
    owner.shutdown()


def _automatic(revision, *, context="selection-r1"):
    return replace(_request(), automatic=True, automatic_revision=revision, context_revision=context)


def test_rapid_saved_automatic_requests_keep_only_latest_and_reject_old_equal(saved_jobs, qtbot):
    panel, submit, _cancel, entered, release, results = saved_jobs
    assert submit(_automatic(1))
    assert entered.wait(timeout=2)
    assert submit(_automatic(2))
    assert submit(_automatic(3))
    assert not submit(_automatic(2))
    assert not submit(_automatic(3))
    release.set()
    qtbot.waitUntil(lambda: len(results) == 2, timeout=5000)
    assert [result.status.value for result in results] == ["cancelled", "succeeded"]
    assert results[-1].value.request.automatic_revision == 3
    assert results[-1].value.request.force_save


def test_manual_saved_run_retains_priority_over_automatic_replacement(saved_jobs, qtbot):
    _panel, submit, _cancel, entered, release, results = saved_jobs
    assert submit(_request())
    assert entered.wait(timeout=2)
    assert not submit(_automatic(1))
    release.set()
    qtbot.waitUntil(lambda: len(results) == 1, timeout=5000)
    assert results[0].status.value == "succeeded"
    assert not results[0].value.request.automatic


def test_saved_automatic_replacement_after_roi_change_uses_new_context(saved_jobs, qtbot):
    panel, submit, _cancel, entered, release, results = saved_jobs
    assert submit(_automatic(1))
    assert entered.wait(timeout=2)
    panel.revision = "selection-r2"
    assert submit(_automatic(2, context="selection-r2"))
    release.set()
    qtbot.waitUntil(lambda: len(results) == 2, timeout=5000)
    assert results[-1].status.value == "succeeded"
    assert results[-1].value.request.context_revision == "selection-r2"
    assert results[0].status.value in {"cancelled", "stale"}


def test_cancel_removes_pending_saved_automatic_replacement(saved_jobs, qtbot):
    _panel, submit, cancel, entered, release, results = saved_jobs
    assert submit(_automatic(1))
    assert entered.wait(timeout=2)
    assert submit(_automatic(2))
    assert cancel()
    release.set()
    qtbot.waitUntil(lambda: len(results) == 1, timeout=5000)
    qtbot.wait(50)
    assert results[0].status.value == "cancelled"
    assert len(results) == 1
