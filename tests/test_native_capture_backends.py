from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from screph_capture import win32_targets

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from screph_capture.contracts import (
    CaptureBackendError,
    CaptureBackendUnavailableError,
    CaptureTargetUnavailableError,
    FramePacket,
    PhysicalRect,
)
from screph_capture.dxcam_backend import (
    DxcamDesktopCaptureBackend,
)
from screph_capture.mss_backend import MssRegionCaptureBackend
from screen_selector.capture.backends.qt_coordinates import (
    qt_logical_rect_to_physical,
)
from screph_capture.wgc_backend import WgcCaptureSession
from screph_capture.win32_targets import MonitorInfo, WindowInfo
from screen_selector.capture.modes.native_capture_processor import (
    NativeCaptureProcessor,
)
from screen_selector.capture.modes.simple.simple_capture_processor import (
    CaptureSettings as ImageCaptureSettings,
)

_APP = QApplication.instance() or QApplication([])


class _FakeMssScreenshot:
    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.bgra = bytes([10, 20, 30, 255]) * width * height


class _FakeMssSession:
    def __init__(self):
        self.grabbed = []
        self.closed = False

    def grab(self, monitor):
        self.grabbed.append(dict(monitor))
        return _FakeMssScreenshot(monitor["width"], monitor["height"])

    def close(self):
        self.closed = True


def test_mss_backend_preserves_negative_virtual_desktop_coordinates():
    native_session = _FakeMssSession()
    backend = MssRegionCaptureBackend(mss_factory=lambda: native_session)

    packet = backend.capture_rect(PhysicalRect(-1920, 40, 3, 2))

    assert native_session.grabbed == [
        {"left": -1920, "top": 40, "width": 3, "height": 2}
    ]
    assert packet.width == 3
    assert packet.height == 2
    assert packet.stride == 12
    assert len(packet.pixels) == 24

    backend.close()
    assert native_session.closed is True


def test_mss_normalizes_gdi_unused_alpha_before_qt_preview():
    from screen_selector.capture.backends.qt_frames import frame_packet_to_pixmap

    native = _FakeMssSession()
    native.grab = lambda _rect: SimpleNamespace(width=1, height=1, bgra=bytes([10, 20, 30, 0]))
    backend = MssRegionCaptureBackend(mss_factory=lambda: native)
    try:
        backend.prepare_rect(PhysicalRect(0, 0, 1, 1))
        packet = backend.latest_frame()
        assert packet.pixels == bytes([10, 20, 30, 255])
        assert frame_packet_to_pixmap(packet).toImage().pixelColor(0, 0).getRgb() == (30, 20, 10, 255)
    finally:
        backend.close()


def test_mss_rejects_a_frame_with_wrong_physical_dimensions():
    native = _FakeMssSession()
    native.grab = lambda _rect: SimpleNamespace(width=1, height=1, bgra=bytes([1, 2, 3, 0]))
    backend = MssRegionCaptureBackend(mss_factory=lambda: native)
    with pytest.raises(CaptureTargetUnavailableError, match="не совпадает"):
        backend.capture_rect(PhysicalRect(0, 0, 2, 2))
    backend.close()
    assert native.closed


def test_mss_rejects_foreign_threads_and_preserves_failed_close(monkeypatch):
    session = _FakeMssSession()
    backend = MssRegionCaptureBackend(mss_factory=lambda: session)
    rect = PhysicalRect(0, 0, 2, 2)
    backend.capture_rect(rect)
    errors = []

    def foreign_thread():
        for operation in (lambda: backend.capture_rect(rect), backend.close):
            try:
                operation()
            except Exception as exc:
                errors.append(exc)

    worker = threading.Thread(target=foreign_thread)
    worker.start()
    worker.join(2)
    assert not worker.is_alive()
    assert len(errors) == 2 and all(isinstance(exc, CaptureBackendError) for exc in errors)
    assert not session.closed and len(session.grabbed) == 1
    close = session.close

    def failed_close():
        raise OSError("cleanup failed")

    monkeypatch.setattr(session, "close", failed_close)
    with pytest.raises(OSError, match="cleanup failed"):
        backend.close()
    assert backend._session is session
    monkeypatch.setattr(session, "close", close)
    backend.close()
    assert session.closed and backend._session is None


class _FakeDxcamCoordinates:
    def __init__(self, left, top, right, bottom):
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom


class _FakeDxcamOutput:
    def __init__(self, device_name, rect):
        self.devicename = device_name
        self.desc = SimpleNamespace(
            DesktopCoordinates=_FakeDxcamCoordinates(
                rect.left,
                rect.top,
                rect.left + rect.width,
                rect.top + rect.height,
            )
        )
        self.attached_to_desktop = True
        self.rotation_angle = 0

    def update_desc(self):
        return None


class _FakeDxcamCamera:
    def __init__(self, create_kwargs, color):
        self.create_kwargs = dict(create_kwargs)
        self.color = color
        self.start_kwargs = None
        self.is_capturing = False
        self.is_released = False
        self.latest_frame_time = 10.0 + color[0] / 1000

    def start(self, **kwargs):
        self.start_kwargs = dict(kwargs)
        self.is_capturing = True

    def grab(self, *, copy):
        if not self.is_capturing:
            return None
        left, top, right, bottom = self.create_kwargs["region"]
        frame = np.empty((bottom - top, right - left, 4), dtype=np.uint8)
        frame[:, :] = self.color
        return frame.copy() if copy else frame

    def release(self):
        self.is_capturing = False
        self.is_released = True

    def stop(self):
        self.is_capturing = False


class _FakeClock:
    def __init__(self, now_ns: int):
        self.now_ns = now_ns

    def __call__(self):
        return self.now_ns

    def advance_ms(self, milliseconds: int):
        self.now_ns += milliseconds * 1_000_000


class _FakeDxcamModule:
    def __init__(self, outputs):
        self.__factory = SimpleNamespace(outputs=outputs)
        self.created = []

    def DXFactory(self):
        return self.__factory

    def create(self, **kwargs):
        color = (
            20 + kwargs["device_idx"] * 40 + kwargs["output_idx"] * 10,
            2,
            3,
            255,
        )
        camera = _FakeDxcamCamera(kwargs, color)
        self.created.append(camera)
        return camera


def _fake_dxcam_module(output_groups):
    module = _FakeDxcamModule(output_groups)
    module.__dict__["__factory"] = module._FakeDxcamModule__factory
    return module


def test_dxcam_backend_composes_region_across_outputs_with_negative_origin():
    module = _fake_dxcam_module(
        [
            [
                _FakeDxcamOutput(
                    r"\\.\DISPLAY1",
                    PhysicalRect(-4, 0, 4, 2),
                ),
                _FakeDxcamOutput(
                    r"\\.\DISPLAY2",
                    PhysicalRect(0, 0, 4, 2),
                ),
            ]
        ]
    )
    backend = DxcamDesktopCaptureBackend(
        module_loader=lambda: module,
        target_fps=30,
    )

    packet = backend.capture_rect(PhysicalRect(-2, 0, 4, 2))
    pixels = np.frombuffer(packet.pixels, dtype=np.uint8).reshape(2, 4, 4)

    assert [camera.create_kwargs["region"] for camera in module.created] == [
        (2, 0, 4, 2),
        (0, 0, 2, 2),
    ]
    assert all(
        camera.create_kwargs["max_buffer_len"] == 2
        for camera in module.created
    )
    assert all(
        camera.start_kwargs["video_mode"] is True
        for camera in module.created
    )
    assert np.all(pixels[:, :2] == [20, 2, 3, 255])
    assert np.all(pixels[:, 2:] == [30, 2, 3, 255])
    assert packet.source_kind == "region"
    assert backend.get_diagnostics()["ring_buffer_size_per_output"] == 2

    backend.close()
    assert all(camera.is_released for camera in module.created)


def test_dxcam_backend_marks_uncovered_desktop_gap_as_opaque_black():
    module = _fake_dxcam_module(
        [
            [
                _FakeDxcamOutput(
                    r"\\.\DISPLAY1",
                    PhysicalRect(-2, 0, 2, 1),
                ),
                _FakeDxcamOutput(
                    r"\\.\DISPLAY2",
                    PhysicalRect(1, 0, 2, 1),
                ),
            ]
        ]
    )
    backend = DxcamDesktopCaptureBackend(module_loader=lambda: module)

    packet = backend.capture_rect(PhysicalRect(-1, 0, 3, 1))
    pixels = np.frombuffer(packet.pixels, dtype=np.uint8).reshape(1, 3, 4)

    assert pixels[0, 1].tolist() == [0, 0, 0, 255]
    assert backend.get_diagnostics()["uncovered_pixels"] == 1


def test_dxcam_backend_rejects_monitor_name_without_matching_output():
    module = _fake_dxcam_module(
        [
            [
                _FakeDxcamOutput(
                    r"\\.\DISPLAY1",
                    PhysicalRect(0, 0, 4, 2),
                )
            ]
        ]
    )
    backend = DxcamDesktopCaptureBackend(module_loader=lambda: module)

    with pytest.raises(CaptureTargetUnavailableError, match="DISPLAY9"):
        backend.prepare_rect(
            PhysicalRect(0, 0, 4, 2),
            source_kind="monitor",
            source_id=r"\\.\DISPLAY9",
        )


def test_win32_monitor_lookup_accepts_qt_display_alias(monkeypatch):
    import screph_capture.win32_targets as targets

    monitor = MonitorInfo(
        handle=10,
        device_name=r"\\.\DISPLAY2",
        rect=PhysicalRect(-1920, 88, 1920, 1080),
        primary=False,
    )
    monkeypatch.setattr(targets, "enumerate_monitors", lambda: [monitor])

    assert targets.get_monitor_by_device_name("DISPLAY2") == monitor


def test_dxcam_backend_reports_worker_without_a_frame():
    module = _fake_dxcam_module(
        [
            [
                _FakeDxcamOutput(
                    r"\\.\DISPLAY1",
                    PhysicalRect(0, 0, 4, 2),
                )
            ]
        ]
    )
    backend = DxcamDesktopCaptureBackend(module_loader=lambda: module)
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    module.created[0].is_capturing = False

    with pytest.raises(CaptureBackendError, match="worker.*остановлен"):
        backend.latest_frame()


def test_dxcam_backend_restarts_active_workers_when_target_fps_changes():
    module = _fake_dxcam_module(
        [
            [
                _FakeDxcamOutput(
                    r"\\.\DISPLAY1",
                    PhysicalRect(0, 0, 4, 2),
                )
            ]
        ]
    )
    backend = DxcamDesktopCaptureBackend(
        module_loader=lambda: module,
        target_fps=30,
    )
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    first_camera = module.created[0]

    backend.set_target_fps(45)

    assert first_camera.is_released is True
    assert len(module.created) == 2
    assert module.created[1].start_kwargs["target_fps"] == 45


def test_dxcam_backend_restarts_workers_when_display_topology_changes():
    output = _FakeDxcamOutput(
        r"\\.\DISPLAY1",
        PhysicalRect(0, 0, 4, 2),
    )
    module = _fake_dxcam_module([[output]])
    topology = {"value": ("topology-a",)}
    clock = _FakeClock(10_020_000_000)
    backend = DxcamDesktopCaptureBackend(
        module_loader=lambda: module,
        topology_provider=lambda: topology["value"],
        topology_check_interval_ms=1000,
        clock_ns=clock,
    )
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    first_camera = module.created[0]

    topology["value"] = ("topology-b",)
    clock.advance_ms(1001)
    packet = backend.latest_frame()

    assert packet.width == 4
    assert first_camera.is_released is True
    assert len(module.created) == 2
    diagnostics = backend.get_diagnostics()
    assert diagnostics["topology_restart_count"] == 1
    assert diagnostics["last_topology_error"] == ""


def test_dxcam_backend_reports_selected_monitor_removed_during_recovery():
    display1 = _FakeDxcamOutput(
        r"\\.\DISPLAY1",
        PhysicalRect(0, 0, 4, 2),
    )
    module = _fake_dxcam_module([[display1]])
    topology = {"value": ("topology-a",)}
    clock = _FakeClock(10_020_000_000)
    backend = DxcamDesktopCaptureBackend(
        module_loader=lambda: module,
        topology_provider=lambda: topology["value"],
        topology_check_interval_ms=1000,
        clock_ns=clock,
    )
    backend.prepare_rect(
        PhysicalRect(0, 0, 4, 2),
        source_kind="monitor",
        source_id=r"\\.\DISPLAY1",
    )

    module._FakeDxcamModule__factory.outputs = [
        [
            _FakeDxcamOutput(
                r"\\.\DISPLAY2",
                PhysicalRect(0, 0, 4, 2),
            )
        ]
    ]
    topology["value"] = ("topology-b",)
    clock.advance_ms(1001)

    with pytest.raises(CaptureTargetUnavailableError, match="DISPLAY1"):
        backend.latest_frame()

    diagnostics = backend.get_diagnostics()
    assert diagnostics["state"] == "stopped"
    assert diagnostics["topology_restart_count"] == 1
    assert "DISPLAY1" in diagnostics["last_topology_error"]


def test_dxcam_backend_reports_reused_and_estimated_dropped_frames():
    module = _fake_dxcam_module(
        [
            [
                _FakeDxcamOutput(
                    r"\\.\DISPLAY1",
                    PhysicalRect(0, 0, 4, 2),
                )
            ]
        ]
    )
    clock = _FakeClock(10_020_000_000)
    backend = DxcamDesktopCaptureBackend(
        module_loader=lambda: module,
        topology_provider=lambda: ("stable",),
        target_fps=30,
        clock_ns=clock,
    )
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))

    backend.latest_frame()
    backend.latest_frame()
    module.created[0].latest_frame_time += 0.1
    clock.advance_ms(100)
    backend.latest_frame()

    diagnostics = backend.get_diagnostics()
    assert diagnostics["frames_read"] == 3
    assert diagnostics["reused_output_frames"] == 1
    assert diagnostics["consumer_duplicate_frames"] == 1
    assert diagnostics["estimated_dropped_frames"] == 2
    assert diagnostics["source_frame_age_ms"] == pytest.approx(0)
    assert diagnostics["capture_duration_ms"] >= 0
    assert diagnostics["read_duration_ms"] >= 0
    assert diagnostics["compose_duration_ms"] >= 0


class _FakeCaptureControl:
    def __init__(self):
        self.stop_calls = 0

    def stop(self):
        self.stop_calls += 1

    def wait(self):
        return None


class _FakeWindowsCapture:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.handlers = {}
        self.control = _FakeCaptureControl()
        self.__class__.instances.append(self)

    def event(self, handler):
        self.handlers[handler.__name__] = handler
        return handler

    def start_free_threaded(self):
        return self.control

    def emit_frame(self, array, *, timespan=123_456_789):
        frame = SimpleNamespace(
            frame_buffer=array, timespan=timespan,
            width=array.shape[1],
            height=array.shape[0],
        )
        self.handlers["on_frame_arrived"](frame, object())

    def emit_closed(self):
        self.handlers["on_closed"]()


def _fake_windows_capture_module():
    return SimpleNamespace(WindowsCapture=_FakeWindowsCapture)


def test_wgc_session_copies_callback_pixels_and_targets_exact_monitor():
    _FakeWindowsCapture.instances.clear()
    session = WgcCaptureSession(module_loader=_fake_windows_capture_module)
    session.start_monitor(0x1234)
    capture = _FakeWindowsCapture.instances[-1]
    pixels = np.array([[[1, 2, 3, 4], [5, 6, 7, 8]]], dtype=np.uint8)

    capture.emit_frame(pixels)
    packet = session.latest_frame()
    pixels.fill(0)

    assert capture.kwargs["monitor_index"] == 0x1234
    assert packet is not None
    assert packet.pixels == bytes([1, 2, 3, 4, 5, 6, 7, 8])
    assert packet.source_id == "monitor-index:4660"
    diagnostics = session.get_diagnostics()
    assert diagnostics["state"] == "running"
    assert diagnostics["latest_sequence"] == 1
    assert diagnostics["cursor_capture"] is True

    session.configure(cursor_capture=False, draw_border=True)
    assert capture.control.stop_calls == 1
    assert session.get_diagnostics()["cursor_capture"] is False
    assert session.get_diagnostics()["draw_border"] is True


def test_wgc_native_time_survives_delayed_callback_and_static_frame_reuse(monkeypatch):
    from screph_capture import wgc_backend

    session = WgcCaptureSession(module_loader=_fake_windows_capture_module)
    session.start_monitor(1)
    try:
        capture = _FakeWindowsCapture.instances[-1]
        # The age uses the frame's own clock (QPC), not the unrelated monotonic one.
        monkeypatch.setattr(wgc_backend.time, "monotonic_ns", lambda: 900_000_000_000)
        monkeypatch.setattr(wgc_backend.time, "perf_counter_ns", lambda: 50_000_000_000)
        capture.emit_frame(np.zeros((2, 3, 4), np.uint8), timespan=100_000_000)
        packet = session.latest_frame()
        assert packet.captured_at_ns == 10_000_000_000
        assert session.get_diagnostics()["latest_frame_age_ms"] == 40_000
        monkeypatch.setattr(wgc_backend.time, "perf_counter_ns", lambda: 60_000_000_000)
        assert session.latest_frame() is packet
        assert packet.captured_at_ns == 10_000_000_000
    finally:
        session.stop()


@pytest.mark.parametrize("timespan", [None, 0, -1, True, 1.0, (2**63 - 1)//100+1])
def test_wgc_invalid_native_time_cannot_be_replaced_with_callback_time(timespan):
    session = WgcCaptureSession(module_loader=_fake_windows_capture_module)
    session.start_monitor(1)
    try:
        capture = _FakeWindowsCapture.instances[-1]
        capture.emit_frame(np.zeros((2, 3, 4), np.uint8))
        capture.emit_frame(np.zeros((2, 3, 4), np.uint8), timespan=timespan)
        with pytest.raises(CaptureBackendError, match="win32_timestamp_invalid"):
            session.latest_frame()
    finally:
        session.stop()


def test_wgc_session_ignores_late_callback_from_previous_monitor():
    _FakeWindowsCapture.instances.clear()
    session = WgcCaptureSession(module_loader=_fake_windows_capture_module)
    session.start_monitor(100)
    old_capture = _FakeWindowsCapture.instances[-1]
    session.start_monitor(200)
    new_capture = _FakeWindowsCapture.instances[-1]

    old_capture.emit_frame(np.full((1, 1, 4), 9, dtype=np.uint8))
    assert session.latest_frame() is None

    new_capture.emit_frame(np.full((1, 1, 4), 4, dtype=np.uint8))
    packet = session.latest_frame()
    assert packet is not None
    assert packet.source_id == "monitor-index:200"
    assert packet.pixels == bytes([4, 4, 4, 4])


def test_wgc_session_reports_closed_target():
    _FakeWindowsCapture.instances.clear()
    session = WgcCaptureSession(module_loader=_fake_windows_capture_module)
    session.start_monitor(300)
    _FakeWindowsCapture.instances[-1].emit_closed()

    with pytest.raises(CaptureTargetUnavailableError, match="закрыта"):
        session.latest_frame()


def test_wgc_stop_timeout_retains_owner_and_blocks_new_session(monkeypatch):
    import threading

    _FakeWindowsCapture.instances.clear()
    session = WgcCaptureSession(
        module_loader=_fake_windows_capture_module, stop_timeout_seconds=0.01,
    )
    session.start_monitor(100)
    capture = _FakeWindowsCapture.instances[-1]
    entered, release = threading.Event(), threading.Event()

    def wait():
        entered.set()
        assert release.wait(2)

    monkeypatch.setattr(capture.control, "wait", wait)
    try:
        with pytest.raises(CaptureBackendError, match="не завершилась"):
            session.stop()
        assert entered.wait(1)
        assert session._target == ("monitor", 100)
        assert session._capture is capture
        assert session.get_diagnostics()["state"] == "stopping"
        with pytest.raises(CaptureBackendError, match="не завершилась"):
            session.start_monitor(200)
        assert len(_FakeWindowsCapture.instances) == 1
        assert capture.control.stop_calls == 1
        capture.emit_frame(np.ones((1, 1, 4), dtype=np.uint8))
        with pytest.raises(CaptureTargetUnavailableError, match="закрыта"):
            session.wait_for_frame(1000)
    finally:
        release.set()
        session.stop()
    assert session._target is None
    assert session.get_diagnostics()["state"] == "stopped"
    session.start_monitor(200)
    session.stop()


def test_wgc_failed_stop_keeps_control_for_retry(monkeypatch):
    session = WgcCaptureSession(module_loader=_fake_windows_capture_module)
    session.start_monitor(100)
    capture = _FakeWindowsCapture.instances[-1]
    original_stop = capture.control.stop

    def fail_stop():
        raise RuntimeError("injected stop error")

    monkeypatch.setattr(capture.control, "stop", fail_stop)
    with pytest.raises(CaptureBackendError, match="injected stop error"):
        session.stop()
    assert session._control is capture.control
    assert session.get_diagnostics()["state"] == "stop_failed"
    monkeypatch.setattr(capture.control, "stop", original_stop)
    session.stop()
    assert session._control is None


def _single_output_backend(**kwargs):
    module = _fake_dxcam_module([[_FakeDxcamOutput("DISPLAY1", PhysicalRect(0, 0, 4, 2))]])
    return module, DxcamDesktopCaptureBackend(module_loader=lambda: module, **kwargs)


def test_dxcam_transient_access_loss_is_bounded_and_does_not_reuse_old_pixels(monkeypatch):
    from screph_capture.contracts import CaptureFramePendingError, CaptureFrameTimeoutError

    clock = _FakeClock(10_000_000_000)
    module, backend = _single_output_backend(clock_ns=clock, first_frame_timeout_ms=100)
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    camera = module.created[0]
    grab = camera.grab
    try:
        monkeypatch.setattr(camera, "grab", lambda **_kwargs: None)
        with pytest.raises(CaptureFramePendingError):
            backend.latest_frame()
        clock.advance_ms(99)
        with pytest.raises(CaptureFramePendingError):
            backend.latest_frame()
        monkeypatch.setattr(camera, "grab", grab)
        assert backend.latest_frame().width == 4
        monkeypatch.setattr(camera, "grab", lambda **_kwargs: None)
        with pytest.raises(CaptureFramePendingError):
            backend.latest_frame()
        clock.advance_ms(100)
        with pytest.raises(CaptureFrameTimeoutError):
            backend.latest_frame()
    finally:
        backend.close()


def test_dxcam_camera_claim_prevents_another_session_from_stopping_its_owner():
    module, first = _single_output_backend()
    second = DxcamDesktopCaptureBackend(module_loader=lambda: module)
    first.prepare_rect(PhysicalRect(0, 0, 4, 2))
    try:
        with pytest.raises(CaptureBackendError, match="другой сессией"):
            second.prepare_rect(PhysicalRect(0, 0, 2, 2))
        assert module.created[0].is_capturing
        assert first.latest_frame().width == 4
        assert len(module.created) == 1
        first.close()
        second.prepare_rect(PhysicalRect(0, 0, 2, 2))
        assert second.latest_frame().width == 2
    finally:
        first.close()
        second.close()


def test_dxcam_prepare_cancellation_releases_output_claim(monkeypatch):
    import threading
    from screph_capture.contracts import CaptureCancelledError

    cancel = threading.Event()
    module, backend = _single_output_backend(cancel_event=cancel)
    original = module.create

    def create(**kwargs):
        camera = original(**kwargs)
        def grab(**_kwargs):
            cancel.set()
            return None
        camera.grab = grab
        return camera

    monkeypatch.setattr(module, "create", create)
    with pytest.raises(CaptureCancelledError):
        backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    assert module.created[0].is_released
    monkeypatch.setattr(module, "create", original)
    cancel.clear()
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    backend.close()


def test_dxcam_stop_timeout_does_not_invalidate_camera_and_blocks_restart(monkeypatch):
    module, backend = _single_output_backend()
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    camera = module.created[0]
    original_stop = camera.stop

    def fail_stop():
        raise RuntimeError("capture thread did not stop")

    monkeypatch.setattr(camera, "stop", fail_stop)
    with pytest.raises(CaptureBackendError, match="did not stop"):
        backend.close()
    assert not camera.is_released
    assert backend.get_diagnostics()["state"] == "stop_failed"
    assert backend.get_diagnostics()["pending_release_outputs"] == ["DISPLAY1"]
    with pytest.raises(CaptureBackendError, match="did not stop"):
        backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    assert len(module.created) == 1
    monkeypatch.setattr(camera, "stop", original_stop)
    backend.close()
    assert camera.is_released
    assert backend.get_diagnostics()["pending_release_outputs"] == []
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    assert len(module.created) == 2
    backend.close()


@pytest.mark.parametrize("stage", ["topology", "first_frame"])
def test_dxcam_setup_failure_releases_started_cameras(monkeypatch, stage):
    def fail(*args, **kwargs):
        raise RuntimeError("injected setup failure")

    module, backend = _single_output_backend(**({"topology_provider": fail} if stage == "topology" else {}))
    if stage == "first_frame":
        original_create = module.create

        def create(**kwargs):
            camera = original_create(**kwargs)
            camera.grab = fail
            return camera

        monkeypatch.setattr(module, "create", create)
    with pytest.raises(CaptureBackendError, match="injected setup failure"):
        backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    assert module.created[0].is_released
    assert backend.get_diagnostics()["state"] == "stopped"


def test_dxcam_failed_irreversible_release_is_not_reported_as_closed(monkeypatch):
    module, backend = _single_output_backend()
    backend.prepare_rect(PhysicalRect(0, 0, 4, 2))
    camera = module.created[0]
    releases = []

    def fail_release():
        releases.append(True)
        camera.is_released = True
        raise RuntimeError("native release failed")

    monkeypatch.setattr(camera, "release", fail_release)
    with pytest.raises(CaptureBackendError, match="native release failed"):
        backend.close()
    with pytest.raises(CaptureBackendError, match="restart the application"):
        backend.close()
    assert len(releases) == 1
    assert backend.get_diagnostics()["state"] == "stop_failed"


class _ProcessorDesktopBackend:
    def __init__(self):
        self.calls = []
        self.prepared = []
        self.available_checks = 0
        self.close_calls = 0
        self.target_fps_values = []

    def ensure_available(self):
        self.available_checks += 1

    def prepare_rect(self, rect, *, source_kind="region", source_id=""):
        self.prepared.append((rect, source_kind, source_id))
        return True

    def request_close(self):
        pass

    def set_target_fps(self, target_fps):
        self.target_fps_values.append(target_fps)

    def capture_rect(self, rect, *, source_kind="region", source_id=""):
        self.calls.append((rect, source_kind, source_id))
        return FramePacket(
            sequence=len(self.calls),
            captured_at_ns=1,
            width=rect.width,
            height=rect.height,
            stride=rect.width * 4,
            pixels=bytes([20, 30, 40, 255]) * rect.width * rect.height,
            source_kind=source_kind,
            source_id=source_id or "test",
        )

    def close(self):
        self.close_calls += 1
        return None


def _processor(tmp_path, mode: str, **scope_values):
    from screen_selector.capture.domain.capture_settings import CaptureScopeSettings
    image_settings = ImageCaptureSettings()
    image_settings.output_dir = str(tmp_path)
    capture_settings = SimpleNamespace(capture_scope_settings=CaptureScopeSettings(mode=mode, **scope_values))
    desktop_backend = _ProcessorDesktopBackend()
    processor = NativeCaptureProcessor(image_settings, capture_settings=capture_settings, desktop_session=desktop_backend)
    return processor, desktop_backend, None


def test_native_processor_captures_selected_cross_monitor_region(monkeypatch, tmp_path):
    import screen_selector.capture.modes.native_capture_processor as module

    # Keep monitor geometry independent of the desktop hosting this unit test.
    screens = [
        _FakeScreen("left", QRect(-200, 0, 103, 100), 1.0),
        _FakeScreen("right", QRect(-97, 0, 200, 100), 1.0),
    ]
    monkeypatch.setattr(
        module, "qt_logical_rect_to_physical",
        lambda rect: qt_logical_rect_to_physical(rect, screens=screens),
    )
    processor, desktop_backend, _wgc_session = _processor(
        tmp_path,
        "selected_region",
    )

    pixmap = processor.capture_frame(QRect(-100, 30, 6, 4))

    assert pixmap is not None
    assert (pixmap.width(), pixmap.height()) == (6, 4)
    assert desktop_backend.calls[0][0] == PhysicalRect(-100, 30, 6, 4)
    assert desktop_backend.calls[0][1] == "region"
    assert processor.get_last_frame_context()["capture_target"] == {
        "kind": "region",
        "coordinate_space": "screen_physical_px",
        "rect": {"x": -100, "y": 30, "w": 6, "h": 4},
    }




@pytest.mark.parametrize("operation", ["prepare_capture", "capture_single_frame"])
def test_native_processor_rejects_desktop_capture_without_platform_support(
    monkeypatch, tmp_path, operation
):
    from screph_process import platform_support

    processor, desktop_backend, wgc_session = _processor(tmp_path, "selected_region")
    monkeypatch.setattr(platform_support, "current_platform", lambda: "macos")

    with pytest.raises(CaptureBackendUnavailableError, match="рабочего стола"):
        getattr(processor, operation)(QRect(0, 0, 10, 10))

    assert desktop_backend.calls == []
    assert wgc_session is None




def test_native_processor_routes_selected_monitor_by_device_name(
    monkeypatch,
    tmp_path,
):
    processor, desktop_backend, _wgc_session = _processor(
        tmp_path,
        "selected_monitor",
        monitor_device_name=r"\\.\DISPLAY2",
    )
    import screen_selector.capture.modes.native_capture_processor as module

    monitor = MonitorInfo(
        handle=10,
        device_name=r"\\.\DISPLAY2",
        rect=PhysicalRect(-1920, 88, 1920, 1080),
        primary=False,
    )
    monkeypatch.setattr(
        module,
        "get_monitor_by_device_name",
        lambda device_name: monitor
        if device_name == monitor.device_name
        else pytest.fail("unexpected monitor"),
    )

    pixmap = processor.capture_frame(QRect(0, 0, 1, 1))

    assert pixmap is not None
    assert (pixmap.width(), pixmap.height()) == (1920, 1080)
    assert desktop_backend.calls[0][0] == monitor.rect
    assert desktop_backend.calls[0][2] == monitor.device_name
    assert processor.get_last_frame_context()["capture_target"] == {
        "kind": "monitor",
        "coordinate_space": "screen_physical_px",
        "rect": {"x": -1920, "y": 88, "w": 1920, "h": 1080},
        "monitor_device_name": monitor.device_name,
    }










def test_native_processor_updates_desktop_worker_fps(tmp_path):
    processor, desktop_backend, _wgc_session = _processor(
        tmp_path,
        "selected_region",
    )
    updated_settings = ImageCaptureSettings()
    updated_settings.output_dir = str(tmp_path)
    updated_settings.fps = 48

    processor.update_settings(updated_settings)

    assert desktop_backend.target_fps_values == [48]


class _FakeScreen:
    def __init__(self, name: str, geometry: QRect, dpr: float):
        self._name = name
        self._geometry = geometry
        self._dpr = dpr

    def name(self):
        return self._name

    def geometry(self):
        return self._geometry

    def devicePixelRatio(self):
        return self._dpr


def test_qt_logical_region_is_mapped_to_physical_mixed_dpi_pixels():
    screens = [
        _FakeScreen("primary", QRect(0, 0, 1824, 1026), 1.0),
        _FakeScreen("secondary", QRect(-1920, 88, 1536, 864), 1.25),
    ]

    physical = qt_logical_rect_to_physical(
        QRect(-1920, 88, 1536, 864),
        screens=screens,
    )

    assert physical == PhysicalRect(-1920, 88, 1920, 1080)
