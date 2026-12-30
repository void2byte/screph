from __future__ import annotations

import threading
from dataclasses import replace

import numpy as np
import pytest

from screph_capture.contracts import (
    CaptureBackendError, CaptureCancelledError, CaptureFrameTimeoutError,
    CaptureTargetUnavailableError, FramePacket, PhysicalRect,
)
from screph_capture.wgc_desktop_backend import WgcDesktopCaptureBackend
from screph_capture.win32_targets import MonitorInfo


class _Session:
    def __init__(self, owner, **kwargs):
        self.owner = owner
        self.kwargs = kwargs
        self.stopped = False
        self.packet = None
        self.stop_error = False
        owner.sessions.append(self)

    def start_monitor(self, index):
        self.index = index
        rect = self.owner.monitors[index - 1].rect
        pixels = np.zeros((rect.height, rect.width, 4), dtype=np.uint8)
        pixels[:, :, 0] = np.arange(rect.width) + index * 10
        pixels[:, :, 3] = 255
        self.packet = FramePacket(index, index, rect.width, rect.height, rect.width * 4,
                                  pixels.tobytes(), "monitor", str(index))

    def latest_frame(self):
        return self.packet

    def stop(self):
        if self.stop_error:
            raise CaptureBackendError("still stopping")
        self.stopped = True

    def get_diagnostics(self):
        return {"state": "stopped" if self.stopped else "running"}


class _Desktop:
    def __init__(self):
        # Native order, primary flag, physical position and DISPLAY suffix all
        # differ: none is allowed to silently substitute for the capture index.
        self.monitors = [
            MonitorInfo(12, r"\\.\DISPLAY7", PhysicalRect(2, 0, 4, 2), False),
            MonitorInfo(34, r"\\.\DISPLAY3", PhysicalRect(-4, 0, 4, 2), True),
        ]
        self.sessions = []

    def backend(self, **kwargs):
        return WgcDesktopCaptureBackend(
            monitor_provider=lambda: list(self.monitors),
            session_factory=lambda **options: _Session(self, **options), **kwargs,
        )


def test_physical_crop_composes_native_indexes_negative_origin_and_gap():
    desktop = _Desktop()
    backend = desktop.backend(target_fps=4)
    try:
        packet = backend.capture_rect(PhysicalRect(-2, 0, 6, 2), source_id="exact-region")
        pixels = np.frombuffer(packet.pixels, np.uint8).reshape(2, 6, 4)
        assert list(pixels[0, :, 0]) == [22, 23, 0, 0, 10, 11]
        assert all(pixels[0, :, 3] == 255)
        assert packet.source_id == "exact-region"
        assert [session.index for session in desktop.sessions] == [1, 2]
        assert all(session.kwargs["minimum_update_interval_ms"] == 250 for session in desktop.sessions)
        assert backend.latest_frame() is packet  # Static desktop remains valid.
    finally:
        backend.close()
    assert all(session.stopped for session in desktop.sessions)


def test_exact_monitor_uses_native_index_and_preserves_source_identity():
    desktop = _Desktop()
    monitor = desktop.monitors[1]
    backend = desktop.backend()
    try:
        packet = backend.capture_rect(monitor.rect, source_kind="monitor", source_id=monitor.device_name)
        assert len(desktop.sessions) == 1 and desktop.sessions[0].index == 2
        assert packet.source_id == monitor.device_name and packet.source_kind == "monitor"
    finally:
        backend.close()


def test_desktop_is_opaque_even_where_wgc_excludes_a_window():
    desktop = _Desktop()
    backend = desktop.backend()
    try:
        backend.prepare_rect(PhysicalRect(-4, 0, 4, 2))
        session = desktop.sessions[0]
        session.packet = replace(session.packet, pixels=bytes([2, 3, 4, 0]) * 8, sequence=55)
        assert backend.latest_frame().pixels == bytes([2, 3, 4, 255]) * 8
    finally:
        backend.close()


def test_new_composite_preserves_cropped_bgr_and_fills_gaps_with_opaque_black():
    desktop = _Desktop()
    backend = desktop.backend()
    try:
        original = backend.capture_rect(PhysicalRect(-2, -1, 6, 3), source_id="span")
        right, left = desktop.sessions
        # Two visible pixels per monitor. Bright off-crop pixels and row padding
        # must never leak into the output, even on the second row.
        outside = bytes([255]) * 8
        left.packet = replace(
            left.packet, sequence=3, captured_at_ns=30, stride=20,
            pixels=outside + bytes([1, 2, 3, 0, 4, 5, 6, 127]) + b"pad!"
                 + outside + bytes([7, 8, 9, 255, 10, 11, 12, 1]) + b"pad!",
        )
        right.packet = replace(
            right.packet, sequence=4, captured_at_ns=40,
            pixels=bytes([13, 14, 15, 128, 16, 17, 18, 0]) + outside
                 + bytes([19, 20, 21, 254, 22, 23, 24, 255]) + outside,
        )
        frame = backend.latest_frame()
        black = bytes([0, 0, 0, 255])
        assert frame.pixels == (
            black * 6
            + bytes([1, 2, 3, 255, 4, 5, 6, 255]) + black * 2 + bytes([13, 14, 15, 255, 16, 17, 18, 255])
            + bytes([7, 8, 9, 255, 10, 11, 12, 255]) + black * 2 + bytes([19, 20, 21, 255, 22, 23, 24, 255])
        )
        assert (frame.width, frame.height, frame.stride, frame.pixel_format) == (6, 3, 24, "bgra8")
        assert (frame.source_kind, frame.source_id) == ("region", "span")
        assert frame.sequence == original.sequence + 1 and frame.captured_at_ns == 40
        assert backend.get_diagnostics()["oldest_captured_at_ns"] == 30
        assert backend.latest_frame() is frame
    finally:
        backend.close()


@pytest.mark.parametrize("source_id,rect", [("missing", PhysicalRect(-4, 0, 4, 2)),
    (r"\\.\DISPLAY3", PhysicalRect(-4, 0, 3, 2))])
def test_missing_or_changed_exact_monitor_never_substitutes_another(source_id, rect):
    desktop = _Desktop()
    with pytest.raises(CaptureTargetUnavailableError):
        desktop.backend().prepare_rect(rect, source_kind="monitor", source_id=source_id)
    assert not desktop.sessions


def test_topology_change_invalidates_old_pixels():
    desktop = _Desktop()
    backend = desktop.backend()
    try:
        backend.prepare_rect(PhysicalRect(-4, 0, 4, 2))
        desktop.monitors.reverse()
        backend._next_topology_check = 0
        with pytest.raises(CaptureTargetUnavailableError, match="Конфигурация"):
            backend.latest_frame()
    finally:
        backend.close()


def test_wrong_native_frame_dimensions_fail_instead_of_scaling(monkeypatch):
    desktop = _Desktop()
    backend = desktop.backend()
    try:
        backend.prepare_rect(PhysicalRect(-4, 0, 4, 2))
        session = desktop.sessions[0]
        session.packet = replace(session.packet, width=2, sequence=55)
        with pytest.raises(CaptureTargetUnavailableError, match="физической геометрией"):
            backend.latest_frame()
    finally:
        backend.close()


@pytest.mark.parametrize("cancelled", [False, True])
def test_first_frame_timeout_or_cancellation_releases_all_sessions(monkeypatch, cancelled):
    desktop = _Desktop()
    cancel = threading.Event()
    def pending(_self):
        if cancelled:
            cancel.set()
        return None
    monkeypatch.setattr(_Session, "latest_frame", pending)
    backend = desktop.backend(first_frame_timeout_ms=20, cancel_event=cancel)
    with pytest.raises(CaptureCancelledError if cancelled else CaptureFrameTimeoutError):
        backend.prepare_rect(PhysicalRect(-4, 0, 10, 2))
    assert len(desktop.sessions) == 2 and all(item.stopped for item in desktop.sessions)


def test_failed_native_cleanup_blocks_replacement_but_allows_retry():
    desktop = _Desktop()
    backend = desktop.backend()
    backend.prepare_rect(PhysicalRect(-4, 0, 4, 2))
    desktop.sessions[0].stop_error = True
    with pytest.raises(CaptureBackendError, match="still stopping"):
        backend.close()
    with pytest.raises(CaptureBackendError):
        backend.prepare_rect(PhysicalRect(2, 0, 4, 2))
    assert len(desktop.sessions) == 1
    desktop.sessions[0].stop_error = False
    backend.close()
    backend.prepare_rect(PhysicalRect(2, 0, 4, 2))
    backend.close()
    assert len(desktop.sessions) == 2 and all(item.stopped for item in desktop.sessions)


def test_repeated_recordings_release_every_native_session():
    desktop = _Desktop()
    backend = desktop.backend()
    sequences = []
    for _ in range(6):
        sequences.append(backend.capture_rect(PhysicalRect(-4, 0, 10, 2)).sequence)
        backend.close()
    assert len(set(sequences)) == 6
    assert len(desktop.sessions) == 12 and all(item.stopped for item in desktop.sessions)


def test_cross_monitor_freshness_reports_oldest_contributor_even_when_newest_is_fresh():
    desktop = _Desktop()
    backend = desktop.backend(target_fps=4)
    try:
        backend.capture_rect(PhysicalRect(-2, 0, 6, 2))
        desktop.sessions[0].packet = replace(desktop.sessions[0].packet, captured_at_ns=100, sequence=10)
        desktop.sessions[1].packet = replace(desktop.sessions[1].packet, captured_at_ns=200, sequence=11)
        packet = backend.latest_frame()
        assert packet.captured_at_ns == 200
        assert backend.get_diagnostics()["oldest_captured_at_ns"] == 100
        desktop.sessions[0].packet = replace(desktop.sessions[0].packet, captured_at_ns=250, sequence=12)
        assert backend.latest_frame().captured_at_ns == 250
        assert backend.get_diagnostics()["oldest_captured_at_ns"] == 200
    finally:
        backend.close()


def test_cached_composite_keeps_its_own_contributor_times_until_new_native_pixels():
    desktop = _Desktop()
    backend = desktop.backend(target_fps=4)
    try:
        packet = backend.capture_rect(PhysicalRect(-2, 0, 6, 2))
        oldest = backend.get_diagnostics()["oldest_captured_at_ns"]
        # Callbacks/receipt clocks advancing cannot refresh unchanged native frames.
        for _ in range(4):
            assert backend.latest_frame() is packet
            assert backend.get_diagnostics()["oldest_captured_at_ns"] == oldest
        desktop.sessions[0].packet = replace(desktop.sessions[0].packet, captured_at_ns=100, sequence=10)
        updated = backend.latest_frame()
        assert updated is not packet and updated.sequence > packet.sequence
        # The second monitor's old pixels remain part of this composite.
        assert backend.get_diagnostics()["oldest_captured_at_ns"] == 2
    finally:
        backend.close()
