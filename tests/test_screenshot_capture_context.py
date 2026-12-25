from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from screen_selector.capture.application import single_shot_capture as module
from screph_capture.contracts import CaptureTargetUnavailableError, FramePacket, PhysicalRect
from screph_capture.win32_targets import MonitorInfo
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings, SourceSettings
from window_capture_test_support import session_factory


@pytest.fixture
def capture_selection(monkeypatch):
    settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
        capture_scope_settings=CaptureScopeSettings(mode="selected_monitor", monitor_device_name="DISPLAY7"))
    monitor = MonitorInfo(77, "DISPLAY7", PhysicalRect(-600, 120, 300, 200), False)
    monkeypatch.setattr(module, "supports_screen_capture", lambda: True)
    monkeypatch.setattr(module, "capture_scope_supported", lambda _mode: True)
    monkeypatch.setattr(module.desktop_targets, "get_monitor_by_device_name", lambda _device: monitor)
    monkeypatch.setattr(module.desktop_targets, "get_monitor_for_physical_rect", lambda _rect: monitor)
    return settings, monitor, None


def packet(target):
    rect = target.target.rect
    return FramePacket(1, 123456, rect.width, rect.height, rect.width * 4,
                       bytes(rect.width * rect.height * 4), target.target.kind, target.target.source_id)


def prepared(preparation, qtbot):
    values = []
    def ready():
        target = preparation.poll()
        if target is not None:
            values.append(target)
            return True
        return False
    qtbot.waitUntil(ready)
    return values[-1]


def test_selected_monitor_context_uses_native_physical_bounds(capture_selection):
    settings, monitor, _ = capture_selection
    target = module.freeze_screenshot_target(settings, None).poll()
    context = module.screenshot_context(target, packet(target))
    assert target.target.rect == monitor.rect
    assert context["capture_target"] == {
        "kind": "monitor", "coordinate_space": "screen_physical_px",
        "rect": {"x": -600, "y": 120, "w": 300, "h": 200}, "monitor_device_name": monitor.device_name,
    }
    assert context["capture_origin"] == {"x": -600, "y": 120}
    assert context["device_pixel_ratio"] == 1.0 and context["captured_at_ns"] == 123456
    assert "active_window_handle" not in context


@pytest.mark.parametrize("source", ["media_files", "camera", "stream", "video_file", "image_sequence"])
def test_non_screen_source_is_rejected_without_native_capture(capture_selection, source):
    settings, _, _ = capture_selection
    settings.source_settings.source_type = source
    with pytest.raises(CaptureTargetUnavailableError, match="Экран"):
        module.freeze_screenshot_target(settings, None)


@pytest.mark.parametrize("provider", ["win32", "x11"])
def test_selected_window_uses_same_frame_provenance(capture_selection, session_factory, qtbot, provider):
    settings, _, _ = capture_selection
    session, native = session_factory(provider, selected=True)
    settings.capture_scope_settings = CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint)
    target = prepared(module.freeze_screenshot_target(settings, None, window_session=session), qtbot)
    # A later move is described by the captured frame, not the freeze-time rectangle.
    native.windows = (replace(native.window, rect=PhysicalRect(-700, 90, 5, 4), geometry_revision=2),)
    frame = native.capture(native.window.reference)
    context = module.screenshot_context(target, frame)
    assert context["capture_target"] == {
        "kind": "window", "coordinate_space": "screen_physical_px",
        "rect": {"x": -700, "y": 90, "w": 5, "h": 4},
        "window_hint": native.window.hint.to_dict(), "provider": provider,
        "source_id": native.window.reference.source_id, "geometry_revision": 2,
        "sequence": frame.packet.sequence, "captured_at_ns": frame.packet.captured_at_ns,
    }
    assert context["capture_origin"] == {"x": -700, "y": 90}


def test_saved_window_hint_never_binds_a_new_session(capture_selection, session_factory, qtbot):
    settings, _, _ = capture_selection
    session, native = session_factory()
    settings.capture_scope_settings = CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint)
    preparation = module.freeze_screenshot_target(settings, None, window_session=session)
    with pytest.raises(CaptureTargetUnavailableError, match="Выберите окно"):
        preparation.poll()
    assert session.snapshot()["selected_reference"] is None


def test_monitor_unavailable_does_not_select_primary(capture_selection, monkeypatch):
    settings, _, _ = capture_selection
    def unavailable(_device):
        raise CaptureTargetUnavailableError("missing selected monitor")
    monkeypatch.setattr(module.desktop_targets, "get_monitor_by_device_name", unavailable)
    with pytest.raises(CaptureTargetUnavailableError, match="missing selected monitor"):
        module.freeze_screenshot_target(settings, None)


@pytest.mark.parametrize("mode", ["active_monitor", "follow_active_window"])
def test_ambient_target_is_frozen_before_focus_changes(capture_selection, session_factory, qtbot, mode):
    settings, monitor, _ = capture_selection
    session, native = session_factory()
    settings.capture_scope_settings.mode = mode
    target = prepared(module.freeze_screenshot_target(settings, None, window_session=session), qtbot)
    native.foreground = native.make_window(native_id=789)
    module.validate_screenshot_target(target, session)
    assert target.target.source_id == (monitor.device_name if mode == "active_monitor" else native.window.reference.source_id)
    assert len([call for call in native.calls if call[0] == "foreground"]) == 1


def test_foreground_screph_is_not_bound(capture_selection, session_factory, qtbot):
    import os
    settings, _, _ = capture_selection
    session, native = session_factory()
    native.foreground = native.make_window(process_id=os.getpid())
    settings.capture_scope_settings.mode = "follow_active_window"
    preparation = module.freeze_screenshot_target(settings, None, window_session=session)
    assert preparation.poll() is None
    qtbot.waitUntil(lambda: preparation._ticket.done)
    with pytest.raises(CaptureTargetUnavailableError, match="вне Screph"):
        preparation.poll()
    assert session.snapshot()["selected_reference"] is None


def test_later_selection_invalidates_frozen_window(capture_selection, session_factory, qtbot):
    settings, _, _ = capture_selection
    session, native = session_factory(selected=True)
    settings.capture_scope_settings.mode = "selected_window"
    target = prepared(module.freeze_screenshot_target(settings, None, window_session=session), qtbot)
    other = native.make_window(native_id=999)
    native.windows += (other,)
    ticket = session.select(other.reference)
    qtbot.waitUntil(lambda: ticket.done)
    with pytest.raises(CaptureTargetUnavailableError, match="Выбор окна изменился"):
        module.validate_screenshot_target(target, session)


def test_frame_geometry_mismatch_does_not_publish_unsafe_context(capture_selection):
    settings, _, _ = capture_selection
    target = module.freeze_screenshot_target(settings, None).poll()
    with pytest.raises(CaptureTargetUnavailableError, match="Размер"):
        module.screenshot_context(target, replace(packet(target), width=299))


class _Backend:
    def __init__(self, target, *, pending=False, failure=False, stop_failure=False):
        import threading
        self.target = target
        self.pending = pending
        self.failure = failure
        self.stop_failure = stop_failure
        self.prepared = threading.Event()
        self.operations = []
        self.owner_thread = None

    def set_target_fps(self, fps):
        import threading
        self.owner_thread = threading.get_ident()
        self.operations.append(("fps", fps))

    def prepare_rect(self, rect, **kwargs):
        self.operations.append(("prepare", rect, kwargs))
        self.prepared.set()

    def latest_frame(self):
        if self.failure:
            raise CaptureTargetUnavailableError("backend unavailable")
        return None if self.pending else packet(self.target)

    def close(self):
        import threading
        assert threading.get_ident() == self.owner_thread
        self.operations.append(("close",))
        if self.stop_failure:
            self.stop_failure = False
            raise RuntimeError("native stop failed")


@pytest.fixture
def single_shot(capture_selection, monkeypatch):
    settings, _, _ = capture_selection
    target = module.freeze_screenshot_target(settings, None, "mss").poll()
    monkeypatch.setattr(module, "os", SimpleNamespace(name="test"))
    monkeypatch.setattr(module, "validate_screenshot_target", lambda snapshot, window_session=None: None)
    return target


def test_single_shot_uses_exact_backend_and_closes_on_owner_thread(single_shot, monkeypatch):
    backend = _Backend(single_shot)
    selected = []
    def factory(backend_id):
        selected.append(backend_id)
        return lambda **kwargs: backend
    monkeypatch.setattr(module, "desktop_backend_factory", factory)
    job = module.SingleShotCapture(single_shot)
    job.start()
    assert job.done.wait(2)
    job.thread.join(1)
    assert job.released.is_set() and job.error is None
    assert selected == ["mss"]
    assert backend.operations == [
        ("fps", 30), ("prepare", single_shot.target.rect, {"source_kind": "monitor", "source_id": single_shot.target.source_id}), ("close",),
    ]
    assert job.context["capture_target"]["rect"]["x"] == -600


@pytest.mark.parametrize("outcome", ["cancel", "timeout", "failure"])
def test_single_shot_failure_and_cancel_release_backend(single_shot, monkeypatch, outcome):
    backend = _Backend(single_shot, pending=outcome != "failure", failure=outcome == "failure")
    monkeypatch.setattr(module, "desktop_backend_factory", lambda backend_id: lambda **kwargs: backend)
    job = module.SingleShotCapture(single_shot, timeout_seconds=0.03)
    job.start()
    assert backend.prepared.wait(1)
    if outcome == "cancel":
        job.cancel()
    assert job.done.wait(2)
    job.thread.join(1)
    assert job.frame is None and job.error is not None
    assert job.released.is_set() and not job.thread.is_alive()
    assert backend.operations[-1] == ("close",)


def test_stop_failure_retains_owner_for_explicit_release_retry(single_shot, monkeypatch):
    backend = _Backend(single_shot, stop_failure=True)
    monkeypatch.setattr(module, "desktop_backend_factory", lambda backend_id: lambda **kwargs: backend)
    job = module.SingleShotCapture(single_shot)
    job.start()
    assert job.done.wait(2)
    assert job.frame is None and str(job.error) == "native stop failed"
    assert not job.released.is_set()
    job.retry_release()
    assert job.released.wait(2)
    job.thread.join(1)
    assert not job.thread.is_alive()
    assert backend.operations[-2:] == [("close",), ("close",)]


def test_unrecoverable_native_stop_terminates_worker_and_blocks_new_owner(single_shot, monkeypatch):
    monkeypatch.setattr(module, "_NATIVE_OWNER", None)
    backend = _Backend(single_shot)
    calls = []
    def fail_stop():
        calls.append(1)
        raise RuntimeError("native stop irrecoverable")
    monkeypatch.setattr(backend, "close", fail_stop)
    monkeypatch.setattr(module, "desktop_backend_factory", lambda backend_id: lambda **kwargs: backend)
    job = module.SingleShotCapture(single_shot)
    job.start()
    job.thread.join(2)
    assert not job.thread.is_alive() and job.cleanup_exhausted
    assert job.frame is None and not job.released.is_set() and len(calls) == 4
    assert "Перезапустите" in module.single_shot_availability_error()
    next_job = module.SingleShotCapture(single_shot)
    with pytest.raises(module.CaptureBackendError, match="не освобождён"):
        next_job.start()
    assert not next_job.thread.is_alive()


def test_frame_source_identity_mismatch_rejected(capture_selection):
    settings, _, _ = capture_selection
    target = module.freeze_screenshot_target(settings, None).poll()
    with pytest.raises(CaptureTargetUnavailableError, match="другого источника"):
        module.screenshot_context(target, replace(packet(target), source_id="DISPLAY8"))
