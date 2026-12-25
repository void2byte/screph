from __future__ import annotations

import threading

import pytest

from screph_capture.contracts import (
    CaptureBackendError, CaptureFramePendingError, CaptureFrameTimeoutError,
    FramePacket, PhysicalRect,
)
from screph_capture.desktop_capture_session import DesktopCaptureSession


class _Backend:
    def __init__(self):
        self.calls = []
        self.target = None
        self.fps = 0
        self.prepare_failures = 0
        self.read_error = None
        self.close_failures = 0
        self.entered = threading.Event()
        self.allow_prepare = threading.Event()
        self.allow_prepare.set()
        self.sequence = 0

    def factory(self, *, cancel_event):
        self.cancel = cancel_event
        self._record("create")
        return self

    def _record(self, name):
        self.calls.append((name, threading.get_ident()))

    def set_target_fps(self, fps):
        self._record("fps")
        self.fps = fps

    def prepare_rect(self, rect, *, source_kind, source_id):
        self._record("prepare")
        self.entered.set()
        assert self.allow_prepare.wait(3)
        if self.prepare_failures:
            self.prepare_failures -= 1
            raise CaptureFrameTimeoutError("first frame timeout")
        self.target = (rect, source_kind, source_id)

    def latest_frame(self):
        self._record("read")
        if self.read_error:
            raise self.read_error
        rect, kind, source_id = self.target
        self.sequence += 1
        return FramePacket(
            self.sequence, self.sequence, rect.width, rect.height,
            rect.width * 4, bytes([1, 2, 3, 255]) * rect.width * rect.height,
            kind, source_id,
        )

    def close(self):
        self._record("close")
        if self.close_failures:
            self.close_failures -= 1
            raise CaptureBackendError("native cleanup failed")

    def get_diagnostics(self):
        return {"backend": "fake", "target_fps": self.fps}


def _ready(qtbot, session, rect=PhysicalRect(0, 0, 2, 2)):
    session.prepare_rect(rect)
    qtbot.waitUntil(lambda: session.prepare_rect(rect), timeout=3000)


def test_desktop_session_owns_native_calls_and_rejects_late_target_frames(qtbot):
    backend = _Backend()
    backend.allow_prepare.clear()
    session = DesktopCaptureSession(backend_factory=backend.factory)
    first, second = PhysicalRect(0, 0, 2, 2), PhysicalRect(-20, 4, 3, 2)
    try:
        assert not session.prepare_rect(first, source_id="old")
        assert backend.entered.wait(1)
        assert not session.prepare_rect(second, source_id="new")
        assert session.capture_rect(second, source_id="new") is None
        backend.allow_prepare.set()
        qtbot.waitUntil(lambda: session.prepare_rect(second, source_id="new"))
        packet = session.capture_rect(second, source_id="new")
        assert packet.source_id == "new" and packet.width == 3
        backend.allow_prepare.clear()
        session.set_target_fps(24)
        assert session.capture_rect(second, source_id="new") is None
        backend.allow_prepare.set()
        qtbot.waitUntil(lambda: session.prepare_rect(second, source_id="new"))
        assert backend.fps == 24
    finally:
        backend.allow_prepare.set()
        session.close()
    owners = {owner for _, owner in backend.calls}
    assert len(owners) == 1 and threading.get_ident() not in owners
    assert backend.calls[-1][0] == "close"
    assert not session.get_diagnostics()["owner_thread_alive"]


@pytest.mark.parametrize("failures", [1, 2])
def test_desktop_session_retries_first_frame_once_for_the_same_target(qtbot, failures):
    backend = _Backend()
    backend.prepare_failures = failures
    session = DesktopCaptureSession(backend_factory=backend.factory)
    try:
        session.prepare_rect(PhysicalRect(0, 0, 2, 2))
        qtbot.waitUntil(lambda: session.get_diagnostics()["state"] in {"running", "failed"})
        assert session.get_diagnostics()["recovery_restarts"] == 1
        assert sum(name == "prepare" for name, _ in backend.calls) == 2
        if failures == 1:
            assert session.capture_rect(PhysicalRect(0, 0, 2, 2)) is not None
        else:
            with pytest.raises(CaptureFrameTimeoutError):
                session.capture_rect(PhysicalRect(0, 0, 2, 2))
    finally:
        session.close()


def test_desktop_session_does_not_publish_cached_frame_during_access_loss(qtbot):
    backend = _Backend()
    session = DesktopCaptureSession(backend_factory=backend.factory)
    rect = PhysicalRect(0, 0, 2, 2)
    try:
        _ready(qtbot, session, rect)
        backend.read_error = CaptureFramePendingError("access lost")
        qtbot.waitUntil(lambda: session.get_diagnostics()["state"] == "recovering")
        assert session.capture_rect(rect) is None
        backend.read_error = None
        _ready(qtbot, session, rect)
        assert session.capture_rect(rect) is not None
        assert session.get_diagnostics()["recovery_restarts"] == 0
    finally:
        session.close()


def test_desktop_session_retains_owner_after_cleanup_failure(qtbot):
    backend = _Backend()
    session = DesktopCaptureSession(backend_factory=backend.factory, stop_timeout_seconds=.05)
    _ready(qtbot, session)
    backend.close_failures = 1
    try:
        with pytest.raises(CaptureBackendError, match="cleanup"):
            session.close()
        assert session.get_diagnostics()["state"] == "stop_failed"
        assert session.get_diagnostics()["owner_thread_alive"]
        with pytest.raises(CaptureBackendError, match="останавливается"):
            session.prepare_rect(PhysicalRect(0, 0, 2, 2))
    finally:
        session.close()
    assert not session.get_diagnostics()["owner_thread_alive"]
    _ready(qtbot, session)
    session.close()


def test_desktop_session_cancel_during_prepare_never_publishes_late_frame(qtbot):
    backend = _Backend()
    backend.allow_prepare.clear()
    session = DesktopCaptureSession(backend_factory=backend.factory, stop_timeout_seconds=.01)
    try:
        session.prepare_rect(PhysicalRect(0, 0, 2, 2))
        assert backend.entered.wait(1)
        with pytest.raises(CaptureBackendError, match="останавливается"):
            session.close()
        with pytest.raises(CaptureBackendError, match="останавливается"):
            session.prepare_rect(PhysicalRect(10, 10, 2, 2))
        backend.allow_prepare.set()
        qtbot.waitUntil(lambda: not session.get_diagnostics()["owner_thread_alive"])
        assert session.get_diagnostics()["state"] == "stopped"
    finally:
        backend.allow_prepare.set()
        session.close()


def test_default_backend_uses_wgc_on_its_owner_thread(monkeypatch, qtbot):
    import screph_capture.wgc_desktop_backend as module

    backend = _Backend()
    monkeypatch.setattr(module, "WgcDesktopCaptureBackend", backend.factory)
    session = DesktopCaptureSession()
    try:
        _ready(qtbot, session)
    finally:
        session.close()
    assert session.backend_id == "windows-capture-desktop"
    assert backend.calls
    assert all(thread_id != threading.get_ident() for _, thread_id in backend.calls)


def test_alternative_requires_explicit_selection_and_old_owner_shutdown(monkeypatch, qtbot):
    import screph_capture.desktop_capture_session as module
    import screph_capture.wgc_desktop_backend as wgc_module

    primary, reserve = _Backend(), _Backend()
    primary.read_error = CaptureBackendError("WGC unavailable")
    monkeypatch.setattr(wgc_module, "WgcDesktopCaptureBackend", primary.factory)
    monkeypatch.setattr(module, "MssRegionCaptureBackend", reserve.factory)
    session = DesktopCaptureSession()
    try:
        session.prepare_rect(PhysicalRect(0, 0, 2, 2))
        qtbot.waitUntil(lambda: session.get_diagnostics()["state"] == "failed")
        assert not reserve.calls
        session.select_backend("mss")
        _ready(qtbot, session)
        assert session.backend_id == "mss"
        assert primary.calls[-1][0] == "close"
        assert reserve.calls
    finally:
        session.close()


def test_after_boundary_uses_the_paired_oldest_monitor_time(qtbot):
    backend = _Backend()
    oldest = [0]
    backend.get_diagnostics = lambda: {"backend": "fake", "oldest_captured_at_ns": oldest[0]}
    session = DesktopCaptureSession(backend_factory=backend.factory, target_fps=60)
    try:
        _ready(qtbot, session)
        assert session.capture_rect(PhysicalRect(0, 0, 2, 2), after_ns=1) is None
        oldest[0] = 2
        qtbot.waitUntil(lambda: session.capture_rect(PhysicalRect(0, 0, 2, 2), after_ns=1) is not None)
        packet = session.capture_rect(PhysicalRect(0, 0, 2, 2), after_ns=1)
        assert packet is not None
    finally:
        session.close()
