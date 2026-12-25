"""Synthetic native provider used to exercise the production async consumers."""
from dataclasses import replace
import os
import threading
import time
import uuid

import pytest

from screph_capture.window_capture_session import WindowCaptureSession
from screph_capture.contracts import (
    CaptureFramePendingError, CaptureTargetUnavailableError, FramePacket, PhysicalRect,
)
from screph_capture.window_contracts import WindowInfo, WindowFrame
from screph_capture.window_target import WindowReference


class FakeWindowProvider:
    error_codes = frozenset({"window_target_unavailable", "window_frame_pending", "window_suspend_failed"})

    def __init__(self, provider="x11"):
        self.provider = provider
        self.authority = None
        self.window = None
        self.windows = ()
        self.foreground = None
        self.calls = []
        self.closed = False
        self.close_complete = True
        self.sequence = 0
        self.capture_entered = threading.Event()
        self.capture_release = None
        self.suspend_entered = threading.Event()
        self.suspend_release = None
        self.suspend_failure = False
        self.captured_at_ns = None

    def open(self, **_options):
        self.calls.append(("open", threading.get_ident()))
        self.authority = uuid.uuid4().hex
        self.window = self.make_window()
        self.windows = (self.window,)
        self.foreground = self.window

    def make_window(self, *, native_id=123, title="Target", class_name="TargetClass", process_id=456):
        return WindowInfo(
            WindowReference(self.provider, self.authority, uuid.uuid4().hex, native_id),
            process_id, title, class_name, True, False, PhysicalRect(-600, 120, 5, 4), 1,
        )

    def enumerate_windows(self, exclude_process_id=None, **_options):
        self.calls.append(("enumerate", threading.get_ident()))
        return tuple(window for window in self.windows if window.process_id != exclude_process_id)

    def foreground_window(self, exclude_process_id=None, **_options):
        self.calls.append(("foreground", threading.get_ident()))
        return self.foreground if self.foreground and self.foreground.process_id != exclude_process_id else None

    def resolve(self, reference, **_options):
        self.calls.append(("resolve", threading.get_ident()))
        for window in self.windows:
            if window.reference == reference:
                return window
        error = CaptureTargetUnavailableError("window_target_unavailable")
        error.code = "window_target_unavailable"
        raise error

    def capture(self, reference, *, cursor_capture=False, timeout=2.5, cancelled=None, after_ns=0,
                frame_wait=0.0):
        self.calls.append(("capture", threading.get_ident(), cursor_capture))
        self.capture_entered.set()
        if self.capture_release is not None:
            assert self.capture_release.wait(timeout)
        window = self.resolve(reference)
        if window.minimized or not window.mapped:
            error = CaptureFramePendingError("window_frame_pending")
            error.code = "window_frame_pending"
            raise error
        self.sequence += 1
        packet = FramePacket(self.sequence, self.captured_at_ns or time.monotonic_ns(), window.rect.width, window.rect.height,
                             window.rect.width * 4, bytes(window.rect.width * window.rect.height * 4),
                             "window", reference.source_id)
        return WindowFrame(window, packet)

    def suspend_capture(self, **_options):
        self.calls.append(("suspend", threading.get_ident()))
        self.suspend_entered.set()
        if self.suspend_release is not None:
            assert self.suspend_release.wait(_options.get("timeout", 2.5))
        if self.suspend_failure:
            error = CaptureTargetUnavailableError("window_suspend_failed")
            error.code = "window_suspend_failed"
            raise error
        return None

    def close(self, **_options):
        self.closed = True
        return self.close_complete


@pytest.fixture
def session_factory(qtbot):
    sessions = []

    def create(provider="x11", *, selected=False):
        native = FakeWindowProvider(provider)
        session = WindowCaptureSession(provider_factory=lambda: native)
        sessions.append((session, native))
        ticket = session.open()
        qtbot.waitUntil(lambda: ticket.done)
        assert ticket.poll().ok
        if selected:
            ticket = session.select(native.window.reference)
            qtbot.waitUntil(lambda: ticket.done)
            assert ticket.poll().ok
        return session, native

    yield create
    for session, native in sessions:
        native.close_complete = True
        if native.capture_release is not None:
            native.capture_release.set()
        if native.suspend_release is not None:
            native.suspend_release.set()
        session.request_close()
        session.retry_cleanup()
    for session, native in sessions:
        qtbot.waitUntil(lambda: session.snapshot()["cleanup_complete"] is True
                        and session.snapshot()["thread_alive"] is False, timeout=5000)
