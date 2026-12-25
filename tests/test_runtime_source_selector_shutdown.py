"""The Qt loop stays alive until an owned source resolver actually ends."""

from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtCore import QTimer
from shiboken6 import isValid

from runtime.sources import CoordinateSpace, SourceKind, SourceSpec
from runtime.workbench.ui import source_selector as module
from ui_common.application_shutdown import ApplicationShutdownBarrier


@pytest.fixture
def resolver_case(qapp, qtbot, monkeypatch):
    entered, release, cancelled = threading.Event(), threading.Event(), threading.Event()
    exits = []
    barrier = ApplicationShutdownBarrier(qapp, exit_callback=lambda: exits.append(True))
    monkeypatch.setattr(module, "application_shutdown_barrier", lambda: barrier)

    class Resolver:
        provider_id = "tests.blocked-resolver"
        result = None

        def supported_file_extensions(self):
            return (".mp4",)

        def snapshot_current(self):
            raise AssertionError("fixture has no live source")

        def resolve_file(self, _path, *, timing, is_cancelled, progress):
            entered.set()
            try:
                assert release.wait(5), "fixture resolver was not released"
                if self.result is not None:
                    return self.result
                raise RuntimeError("fixture resolver has ended")
            finally:
                if is_cancelled():
                    cancelled.set()

    selector = module.SourceSelector(Resolver())
    yield selector, entered, release, cancelled, barrier, exits
    if isValid(selector):
        selector.shutdown()
    release.set()
    qtbot.waitUntil(lambda: not module._ACTIVE_SOURCE_RESOLUTIONS, timeout=3000)
    if isValid(selector):
        selector.close()
        selector.deleteLater()
    barrier.deleteLater()


def _start(case, qtbot):
    selector, entered, *_rest = case
    selector.resolve_path("fixture-source.mp4")
    qtbot.waitUntil(entered.is_set, timeout=2000)
    assert len(module._ACTIVE_SOURCE_RESOLUTIONS) == 1
    return next(iter(module._ACTIVE_SOURCE_RESOLUTIONS))


def test_accepted_shutdown_retains_slow_resolver_without_blocking_gui(resolver_case, qtbot):
    selector, _entered, release, cancelled, barrier, exits = resolver_case
    operation = _start(resolver_case, qtbot)
    selector.shutdown()
    started = time.monotonic()
    barrier._begin_shutdown()
    assert time.monotonic() - started < .5
    heartbeat = []
    QTimer.singleShot(10, lambda: heartbeat.append(True))
    qtbot.waitUntil(lambda: bool(heartbeat), timeout=500)
    assert not exits
    assert operation in module._ACTIVE_SOURCE_RESOLUTIONS
    assert barrier.snapshot()["resource_count"] == 1
    release.set()
    qtbot.waitUntil(lambda: bool(exits), timeout=2000)
    assert cancelled.is_set()
    assert not module._ACTIVE_SOURCE_RESOLUTIONS
    assert barrier.snapshot()["resource_count"] == 0


def test_cancel_discards_late_result_and_allows_a_new_resolution(resolver_case, qtbot):
    selector, _entered, release, _cancelled, _barrier, _exits = resolver_case
    source = SourceSpec(
        source_id="source:fixture", kind=SourceKind.VIDEO,
        source_ref="artifact://fixture.mp4", source_revision="sha256:fixture",
        coordinate_space=CoordinateSpace("space:fixture", "1", 12, 8),
    )
    selector._resolver.result = source
    resolved = []
    selector.source_resolved.connect(resolved.append)
    _start(resolver_case, qtbot)
    selector.cancel_resolution()
    release.set()
    qtbot.waitUntil(lambda: not module._ACTIVE_SOURCE_RESOLUTIONS, timeout=2000)
    assert not resolved
    assert selector.file_button.isEnabled()
    selector.resolve_path("next-fixture-source.mp4")
    qtbot.waitUntil(lambda: bool(resolved), timeout=2000)
    assert resolved == [source]


def test_deleted_selector_keeps_app_owned_resolver_until_thread_end(resolver_case, qtbot):
    selector, _entered, release, cancelled, barrier, exits = resolver_case
    operation = _start(resolver_case, qtbot)
    selector.deleteLater()
    qtbot.waitUntil(lambda: not isValid(selector))
    assert operation.cancellation.is_set()
    assert operation in module._ACTIVE_SOURCE_RESOLUTIONS
    assert barrier.snapshot()["resource_count"] == 1
    release.set()
    qtbot.waitUntil(lambda: not module._ACTIVE_SOURCE_RESOLUTIONS, timeout=2000)
    assert cancelled.is_set()
    assert barrier.snapshot()["resource_count"] == 0
    assert not exits


def test_finished_signal_cannot_admit_replacement_before_native_thread_proof(
    resolver_case, qtbot, monkeypatch
):
    native_finished = threading.Event()
    original_thread = module._SourceResolutionWorker
    waits = []

    class ThreadWithDelayedProof(original_thread):
        def wait(self, timeout):
            waits.append(timeout)
            if not native_finished.is_set():
                return False
            return super().wait(timeout)

    monkeypatch.setattr(module, "_SourceResolutionWorker", ThreadWithDelayedProof)
    selector, _entered, release, _cancelled, barrier, _exits = resolver_case
    operation = _start(resolver_case, qtbot)
    try:
        release.set()
        qtbot.waitUntil(operation.thread.isFinished, timeout=2000)
        qtbot.waitUntil(lambda: bool(waits), timeout=1000)
        assert operation in module._ACTIVE_SOURCE_RESOLUTIONS
        assert barrier.snapshot()["resource_count"] == 1
        with pytest.raises(RuntimeError, match="already active"):
            selector.resolve_path("replacement-source.mp4")
        assert all(timeout == 0 for timeout in waits)
    finally:
        native_finished.set()
    qtbot.waitUntil(lambda: not module._ACTIVE_SOURCE_RESOLUTIONS, timeout=2000)
    assert selector._thread is None


@pytest.mark.parametrize("raises", [False, True])
def test_failed_native_start_releases_reservation_and_reports_failure(
    resolver_case, qtbot, monkeypatch, raises
):
    class NeverStarted(module._SourceResolutionWorker):
        def start(self):
            if raises:
                raise RuntimeError("fixture native start failed")

    monkeypatch.setattr(module, "_SourceResolutionWorker", NeverStarted)
    selector, entered, _release, _cancelled, barrier, _exits = resolver_case
    failures = []
    selector.resolution_failed.connect(failures.append)
    if raises:
        with pytest.raises(RuntimeError, match="native start failed"):
            selector.resolve_path("fixture-source.mp4")
    else:
        selector.resolve_path("fixture-source.mp4")
        assert failures == ["Не удалось запустить проверку источника."]
    assert not entered.is_set()
    assert selector._thread is None
    assert not module._ACTIVE_SOURCE_RESOLUTIONS
    assert barrier.snapshot()["resource_count"] == 0
