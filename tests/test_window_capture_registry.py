"""Window sessions survive widget destruction until both cleanup gates settle."""
from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
import weakref

import pytest
from PySide6.QtCore import QEvent, QObject, QTimer
from shiboken6 import delete

from screen_selector.capture.application.window_capture_registry import WindowCaptureRegistry
from ui_common.application_shutdown import ApplicationShutdownBarrier


class Session:
    def __init__(self):
        self.state = {"state": "active", "thread_alive": True, "cleanup_complete": False,
                      "error_code": "", "cleanup_error_code": ""}
        self.close_calls = self.retry_calls = 0
        self.retry_admitted = True

    def snapshot(self):
        return dict(self.state)

    def request_close(self):
        self.close_calls += 1
        self.state["state"] = "closing"

    def retry_cleanup(self, *, timeout):
        assert timeout > 0
        self.retry_calls += 1
        return self.retry_admitted


@pytest.fixture
def registry(qapp, qtbot):
    quits = []
    barrier = ApplicationShutdownBarrier(qapp, exit_callback=lambda: quits.append(True))
    instance = WindowCaptureRegistry(qapp, shutdown_barrier=barrier)
    yield instance, quits
    qapp.removeEventFilter(barrier)
    barrier._timer.stop()
    instance._timer.stop()
    delete(instance)
    delete(barrier)


def test_separate_owners_and_both_cleanup_gates(registry, qtbot):
    registry, _quits = registry
    first_owner, second_owner = QObject(), QObject()
    first, second = Session(), Session()
    registry.retain(first, owner=first_owner)
    registry.retain(second, owner=second_owner)
    with pytest.raises(ValueError, match="already_owned"):
        registry.retain(first, owner=second_owner)
    registry.release(first)
    assert first.close_calls == 1 and second.close_calls == 0

    first.state["cleanup_complete"] = True
    registry._poll_cleanup()
    assert registry.snapshot()["session_count"] == 2
    first.state["thread_alive"] = False
    qtbot.waitUntil(lambda: registry.snapshot()["session_count"] == 1)
    assert second.close_calls == 0
    delete(first_owner)
    assert first.close_calls == 1  # Settled ownership disconnected the signal.
    delete(second_owner)


def test_destroyed_widget_does_not_drop_live_session(registry, qtbot):
    registry, _quits = registry
    owner = QObject()
    session = Session()
    reference = weakref.ref(session)
    registry.retain(session, owner=owner)
    delete(owner)
    assert session.close_calls == 1
    del session
    gc.collect()
    assert reference() is not None
    assert registry.snapshot()["session_count"] == 1

    reference().state.update(thread_alive=False, cleanup_complete=True)
    qtbot.waitUntil(lambda: registry.snapshot()["session_count"] == 0)
    gc.collect()
    assert reference() is None


def test_quit_waits_for_cleanup_and_explicit_retry(registry, qapp, qtbot):
    registry, quits = registry
    owner, session = QObject(), Session()
    registry.retain(session, owner=owner)
    blocked = []
    registry.cleanup_blocked.connect(blocked.append)
    assert registry._shutdown_barrier.eventFilter(qapp, QEvent(QEvent.Type.Quit)) is True
    assert session.close_calls == 1
    assert registry.quitting and not quits
    with pytest.raises(RuntimeError, match="quitting"):
        registry.retain(Session(), owner=owner)

    session.state.update(thread_alive=False, cleanup_error_code="window_cleanup_incomplete")
    qtbot.waitUntil(lambda: len(blocked) == 1)
    registry._poll_cleanup()
    assert len(blocked) == 1
    assert not quits and registry.snapshot()["session_count"] == 1
    assert session.retry_calls == 0
    assert registry.retry_cleanup(session, timeout=.1) is True
    assert session.retry_calls == 1
    session.state["cleanup_complete"] = True
    qtbot.waitUntil(lambda: quits == [True])
    assert registry.snapshot()["session_count"] == 0
    assert registry._shutdown_barrier.snapshot()["resource_count"] == 0
    delete(owner)


def test_unconfirmed_or_failed_status_is_retained(registry, monkeypatch):
    registry, _quits = registry
    owner, session = QObject(), Session()
    registry.retain(session, owner=owner)
    registry.release(session)
    # Truthy values are not proof from the session's exact boolean contract.
    session.state.update(thread_alive=0, cleanup_complete=1)
    registry._poll_cleanup()
    assert registry.snapshot()["session_count"] == 1

    def broken_snapshot():
        raise RuntimeError("private native diagnostic")

    monkeypatch.setattr(session, "snapshot", broken_snapshot)
    blocked = []
    registry.cleanup_blocked.connect(blocked.append)
    registry._poll_cleanup()
    assert blocked[-1]["error_code"] == "window_session_snapshot_failed"
    assert registry.snapshot()["session_count"] == 1
    assert "private" not in repr(registry.snapshot())
    delete(owner)


def test_emergency_stop_requests_close_once(registry):
    registry, _quits = registry
    owner, session = QObject(), Session()
    registry.retain(session, owner=owner)
    registry._emergency_stop()
    registry._emergency_stop()
    assert session.close_calls == 1
    assert registry.snapshot()["session_count"] == 1
    delete(owner)


def test_real_quit_event_keeps_event_loop_until_worker_exit():
    script = textwrap.dedent('''
        import json
        from PySide6.QtCore import QObject, QTimer
        from PySide6.QtWidgets import QApplication
        from screen_selector.capture.application.window_capture_registry import WindowCaptureRegistry

        app = QApplication([])
        trace = []
        class Session:
            alive = True
            complete = False
            def snapshot(self):
                return {"thread_alive": self.alive, "cleanup_complete": self.complete}
            def request_close(self):
                trace.append("close_requested")
                QTimer.singleShot(30, self.native_closed)
                QTimer.singleShot(80, self.worker_exited)
            def native_closed(self):
                self.complete = True
                trace.append("native_cleanup_confirmed")
            def worker_exited(self):
                self.alive = False
                trace.append("worker_exit_confirmed")

        owner = QObject()
        session = Session()
        registry = WindowCaptureRegistry(app)
        registry.retain(session, owner=owner)
        QTimer.singleShot(0, app.quit)
        app.exec()
        trace.append("event_loop_exited")
        assert registry.snapshot()["session_count"] == 0
        print(json.dumps(trace))
    ''')
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        "close_requested", "native_cleanup_confirmed", "worker_exit_confirmed", "event_loop_exited",
    ]


def test_registry_retains_real_worker_session_through_failed_cleanup(registry, qtbot):
    from screph_capture.window_capture_session import WindowCaptureSession
    from screph_capture.contracts import CaptureCancelledError

    class Provider:
        error_codes = frozenset()
        authority = "a" * 32

        def __init__(self):
            self.entered = threading.Event()
            self.may_release = threading.Event()
            self.close_threads = []

        def open(self, *, timeout, cancelled):
            self.entered.set()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if cancelled():
                    raise CaptureCancelledError()
                self.may_release.wait(.01)
            raise TimeoutError("fixture open deadline")

        def close(self, *, timeout):
            self.close_threads.append(threading.get_ident())
            return self.may_release.is_set()

    registry, _quits = registry
    provider, owner = Provider(), QObject()
    session = WindowCaptureSession(provider_factory=lambda: provider, cleanup_timeout=.1)
    registry.retain(session, owner=owner)
    ticket = session.open(timeout=2)
    heartbeat = QTimer(registry)
    ticks = []
    heartbeat.setInterval(1)
    heartbeat.timeout.connect(lambda: ticks.append(True))
    try:
        qtbot.waitUntil(provider.entered.is_set)
        heartbeat.start()
        qtbot.waitUntil(lambda: len(ticks) >= 3)
        assert ticket.poll() is None
        delete(owner)
        qtbot.waitUntil(lambda: session.snapshot()["thread_alive"] is False)
        assert ticket.poll().error_kind == "cancelled"
        assert session.snapshot()["cleanup_complete"] is False
        assert registry.snapshot()["session_count"] == 1
        assert len(provider.close_threads) == 1

        provider.may_release.set()
        assert registry.retry_cleanup(session, timeout=.1) is True
        qtbot.waitUntil(lambda: registry.snapshot()["session_count"] == 0)
        assert session.snapshot()["cleanup_complete"] is True
        assert all(worker != threading.get_ident() for worker in provider.close_threads)
    finally:
        heartbeat.stop()
        provider.may_release.set()
        session.request_close()
        qtbot.waitUntil(lambda: session.snapshot()["thread_alive"] is False)
        if not session.snapshot()["cleanup_complete"]:
            session.retry_cleanup(timeout=.1)
            qtbot.waitUntil(lambda: session.snapshot()["thread_alive"] is False)
