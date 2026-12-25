"""Cancellation remains responsive while thread-affine source cleanup runs."""
from __future__ import annotations

import threading

from screen_selector.capture.application.source_provider import _BaseSourceSession


def test_stop_and_cleanup_snapshot_do_not_wait_for_native_release():
    entered, release, observed = threading.Event(), threading.Event(), threading.Event()
    errors, snapshots = [], []

    class Source(_BaseSourceSession):
        def _close_resources(self):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("test did not release the native cleanup")

    source = Source(None, "source-release")

    def close_on_owner():
        try:
            source.close("owner_close")
        except Exception as error:
            errors.append(error)

    def request_from_ui():
        source.request_stop("application_shutdown")
        snapshots.append(source.cleanup_complete)
        observed.set()

    owner = threading.Thread(target=close_on_owner)
    observer = threading.Thread(target=request_from_ui)
    owner.start()
    try:
        assert entered.wait(1)
        observer.start()
        assert observed.wait(1), "stop or status inspection waited for native cleanup"
        assert snapshots == [False]
    finally:
        release.set()
        owner.join(3)
        if observer.ident is not None:
            observer.join(3)
    assert not owner.is_alive() and not observer.is_alive() and not errors
    assert source.cleanup_complete is True


def test_release_failure_keeps_source_unproven_until_same_reader_retries():
    failed, retry = threading.Event(), threading.Event()
    calls, errors = [], []

    class Source(_BaseSourceSession):
        def _read_next(self, timeout):
            return None

        def _close_resources(self):
            calls.append(threading.current_thread())
            if len(calls) == 1:
                raise OSError("native release is still pending")

    source = Source(None, "source-retry")

    def reader():
        try:
            source.read_next()
            try:
                source.close("reader_finished")
            except OSError:
                failed.set()
            else:
                raise AssertionError("test expected a failed native release")
            if not retry.wait(3):
                raise TimeoutError("test did not request cleanup retry")
            source.close("retry_cleanup")
        except Exception as error:
            errors.append(error)

    owner = threading.Thread(target=reader)
    owner.start()
    try:
        assert failed.wait(1)
        source.request_stop("user_stop")
        assert source.cleanup_complete is False
        assert source._reader_thread is owner
    finally:
        retry.set()
        owner.join(3)
    assert not owner.is_alive() and not errors
    assert calls == [owner, owner]
    assert source.cleanup_complete is True
