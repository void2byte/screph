from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QWidget, QLineEdit
from shiboken6 import delete, isValid

from screen_selector.capture.application.single_shot_capture import ScreenshotTarget, screenshot_settings_key
from screph_capture.contracts import CaptureTarget, FramePacket, PhysicalRect
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings, SourceSettings
from screen_selector.selector.application import screenshot_service as module


class FakeCapture:
    instances = []
    delayed = False
    failure = None

    def __init__(self, target, **_options):
        self.target = target
        self.done = threading.Event()
        self.released = threading.Event()
        self.cancelled = False
        self.frame = FramePacket(1, 1, 2, 2, 8, bytes(16), "monitor", "DISPLAY7")
        self.context = {"capture_target": {"kind": "monitor", "rect": {"x": -2, "y": 3, "w": 2, "h": 2}}}
        self.error = self.failure
        self.instances.append(self)

    def start(self):
        if not self.delayed:
            self.done.set()
            self.released.set()

    def cancel(self):
        self.cancelled = True
        self.done.set()
        self.released.set()

    def retry_release(self):
        pass


@pytest.fixture
def screenshot_service(qtbot, monkeypatch, tmp_path):
    main = QWidget()
    qtbot.addWidget(main)
    settings = SimpleNamespace(source_settings=SourceSettings(), capture_scope_settings=CaptureScopeSettings(mode="selected_monitor", monitor_device_name="DISPLAY7"), fps=30)
    target = ScreenshotTarget(CaptureTarget("monitor", PhysicalRect(-2, 3, 2, 2), source_id="DISPLAY7"), "selected_monitor", screenshot_settings_key(settings, None, None), "windows-capture-desktop", 30)
    service = module.ScreenshotService(main, str(tmp_path), parent=main)
    monkeypatch.setattr(service, "_capture_selection", lambda: (settings, None, None))
    monkeypatch.setattr(service, "prepare_screenshot_target", lambda on_finished: (on_finished(target), True)[1])
    monkeypatch.setattr(service, "_windows_hidden", lambda: all(not record.reference().isVisible() for record in service._windows if record.reference() is not None and not record.closed))
    FakeCapture.instances = []
    FakeCapture.delayed = False
    FakeCapture.failure = None
    monkeypatch.setattr(module, "SingleShotCapture", FakeCapture)
    yield service, main, settings, target
    if isValid(service):
        service.cancel_pending_screenshot()


def test_explicit_capture_restores_maximized_and_other_window_before_ready(screenshot_service, qtbot):
    service, main, _, _ = screenshot_service
    other, hidden = QWidget(), QWidget()
    qtbot.addWidget(other)
    qtbot.addWidget(hidden)
    main.showMaximized()
    other.showMinimized()
    original = [(main, main.windowState()), (other, other.windowState())]
    captured = []
    def ready(pixmap):
        captured.append(pixmap)
        for window, state in original:
            assert window.isVisible()
            assert window.windowState() == state
        assert not hidden.isVisible()
    service.screenshot_ready.connect(ready)
    assert service.request_screenshot()
    assert not main.isVisible() and not other.isVisible()
    assert not service.request_screenshot()
    qtbot.waitUntil(lambda: bool(captured))
    assert len(FakeCapture.instances) == 1
    assert service.get_last_capture_pixmap().size() == captured[0].size()
    hint = service.get_last_capture_context_hint()
    hint["capture_target"]["kind"] = "changed"
    assert service.get_last_capture_context_hint()["capture_target"]["kind"] == "monitor"


def test_capture_failure_restores_windows(screenshot_service, qtbot):
    service, main, _, _ = screenshot_service
    main.showMaximized()
    state = main.windowState()
    FakeCapture.failure = RuntimeError("backend failed")
    errors = []
    service.screenshot_failed.connect(errors.append)
    assert service.request_screenshot()
    qtbot.waitUntil(lambda: bool(errors))
    assert errors == ["backend failed"]
    assert main.isVisible() and main.windowState() == state


@pytest.mark.parametrize("reason, logged_code", [
    ("x11_property_invalid", "x11_property_invalid"),
    ("private_path /home/user/session.png token=secret\nforged line", "details_redacted"),
    ("unknown_private_identifier", "details_redacted"),
    ("x11_property_invalid" + "x" * 1024, "details_redacted"),
])
def test_screenshot_failure_logs_only_allowlisted_native_code(
    screenshot_service, caplog, reason, logged_code,
):
    service, _, _, _ = screenshot_service
    errors, statuses = [], []
    service.screenshot_failed.connect(errors.append)
    service.status_update.connect(statuses.append)
    with caplog.at_level("WARNING", logger=module.__name__):
        service._fail(reason)
    assert errors == statuses == [reason]
    assert caplog.records[-1].getMessage() == (
        f"selector.screenshot.failed native_code={logged_code}"
    )


@pytest.mark.parametrize("mutation", ["guard", "source"])
def test_stale_request_does_not_publish(screenshot_service, qtbot, mutation):
    service, main, settings, _ = screenshot_service
    main.show()
    guard = [True]
    completed = []
    service.screenshot_ready.connect(completed.append)
    FakeCapture.delayed = True
    assert service.request_screenshot(should_capture=lambda: guard[0])
    qtbot.waitUntil(lambda: bool(FakeCapture.instances))
    if mutation == "guard":
        guard[0] = False
    else:
        settings.source_settings.source_type = "camera"
    qtbot.waitUntil(lambda: service._target is None)
    assert FakeCapture.instances[0].cancelled
    assert completed == [] and main.isVisible()


def test_cancel_restores_initially_minimized_window(screenshot_service, qtbot):
    service, main, _, _ = screenshot_service
    main.showMinimized()
    state = main.windowState()
    assert service.request_screenshot()
    service.cancel_pending_screenshot()
    assert main.isVisible() and main.windowState() == state
    assert not service._timer.isActive()
    assert FakeCapture.instances == []


def test_close_and_deleted_windows_are_not_revived(screenshot_service, qtbot):
    service, main, _, _ = screenshot_service
    closed, destroyed = QWidget(), QWidget()
    qtbot.addWidget(closed)
    main.show()
    closed.show()
    destroyed.show()
    assert service.request_screenshot()
    closed.close()
    delete(destroyed)
    service.cancel_pending_screenshot()
    assert main.isVisible() and not closed.isVisible()


@pytest.mark.parametrize("provider", ["win32", "x11"])
def test_deliberately_selected_own_window_stays_visible(screenshot_service, qtbot, monkeypatch, provider):
    from dataclasses import replace
    from screph_capture.window_target import WindowReference
    service, main, settings, target = screenshot_service
    main.show()
    reference = WindowReference(provider, "a" * 32, "b" * 32, int(main.winId()))
    settings.capture_scope_settings.mode = "selected_window"
    target = replace(target, target=CaptureTarget("window", PhysicalRect(0, 0, 2, 2), window_reference=reference),
                     scope_mode="selected_window", selection_reference=reference,
                     settings_key=screenshot_settings_key(settings, None, None))
    monkeypatch.setattr(service, "_window_session", lambda: SimpleNamespace(snapshot=lambda: {
        "state": "active", "epoch": target.epoch, "selection_revision": target.selection_revision,
        "selected_reference": reference,
    }))
    assert service.request_screenshot(frozen_target=target)
    assert main.isVisible() and service._windows == []
    service.cancel_pending_screenshot()

def test_visibility_readiness_has_bounded_failure(screenshot_service, qtbot, monkeypatch):
    service, main, _, _ = screenshot_service
    main.show()
    errors = []
    service.screenshot_failed.connect(errors.append)
    monkeypatch.setattr(service, "_windows_hidden", lambda: False)
    assert service.request_screenshot()
    service._visibility_deadline = 0
    qtbot.waitUntil(lambda: bool(errors))
    assert FakeCapture.instances == [] and main.isVisible()


def test_service_deletion_cancels_native_owner(screenshot_service, qtbot):
    service, main, _, _ = screenshot_service
    main.showMaximized()
    state = main.windowState()
    FakeCapture.delayed = True
    assert service.request_screenshot()
    qtbot.waitUntil(lambda: bool(FakeCapture.instances))
    job = FakeCapture.instances[0]
    delete(service)
    assert job.cancelled
    assert main.isVisible() and main.windowState() == state


def test_native_cleanup_continues_after_service_deletion_and_blocks_recreated_service(screenshot_service, qtbot, monkeypatch, tmp_path):
    from screen_selector.capture.application import single_shot_capture as native
    service, main, _, target = screenshot_service
    release_allowed = threading.Event()
    cleanup_started = threading.Event()
    cleanup_calls = []
    class Backend:
        def set_target_fps(self, fps):
            pass
        def prepare_rect(self, rect, **kwargs):
            pass
        def latest_frame(self):
            return FramePacket(1, 1, 2, 2, 8, bytes(16), "monitor", "DISPLAY7")
        def close(self):
            cleanup_calls.append(threading.get_ident())
            cleanup_started.set()
            if len(cleanup_calls) == 1:
                raise RuntimeError("native stop still pending")
            if not release_allowed.wait(2):
                raise RuntimeError("release not ready")
    monkeypatch.setattr(native, "os", SimpleNamespace(name="test"))
    monkeypatch.setattr(native, "validate_screenshot_target", lambda snapshot, window_session=None: None)
    monkeypatch.setattr(native, "desktop_backend_factory", lambda backend_id: lambda **kwargs: Backend())
    monkeypatch.setattr(module, "SingleShotCapture", native.SingleShotCapture)
    main.showMaximized()
    state = main.windowState()
    assert service.request_screenshot()
    qtbot.waitUntil(lambda: cleanup_started.is_set())
    job = service._job
    delete(service)
    assert job.cancelled.is_set()
    assert main.isVisible() and main.windowState() == state
    recreated = module.ScreenshotService(main, str(tmp_path), parent=main)
    errors = []
    recreated.screenshot_failed.connect(errors.append)
    assert not recreated.request_screenshot(frozen_target=target)
    assert errors and not main.isHidden()
    release_allowed.set()
    assert job.released.wait(2)
    job.thread.join(1)
    assert not job.thread.is_alive()
    assert len(set(cleanup_calls)) == 1
    assert native.single_shot_availability_error() == ""
    recreated.cancel_pending_screenshot()


def test_cancellation_is_terminal_once_and_next_request_is_accepted(screenshot_service, qtbot):
    service, main, _, _ = screenshot_service
    main.showMaximized()
    cancelled, ready = [], []
    service.screenshot_cancelled.connect(lambda: cancelled.append(1))
    service.screenshot_ready.connect(ready.append)
    FakeCapture.delayed = True
    current = [True]
    assert service.request_screenshot(should_capture=lambda: current[0])
    qtbot.waitUntil(lambda: bool(FakeCapture.instances))
    current[0] = False
    qtbot.waitUntil(lambda: bool(cancelled))
    assert cancelled == [1] and service._target is None and main.isVisible()
    service.cancel_pending_screenshot()
    assert cancelled == [1]
    FakeCapture.delayed = False
    assert service.request_screenshot()
    qtbot.waitUntil(lambda: bool(ready))


def test_capture_restores_original_focus_target(screenshot_service, qtbot, monkeypatch):
    service, main, _, _ = screenshot_service
    field = QLineEdit(main)
    main.show()
    main.activateWindow()
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)
    from unittest.mock import Mock
    focus_restore = Mock(wraps=field.setFocus)
    activation_restore = Mock(wraps=main.activateWindow)
    monkeypatch.setattr(field, "setFocus", focus_restore)
    monkeypatch.setattr(main, "activateWindow", activation_restore)
    ready = []
    service.screenshot_ready.connect(ready.append)
    assert service.request_screenshot()
    qtbot.waitUntil(lambda: bool(ready))
    focus_restore.assert_called_once_with(Qt.FocusReason.OtherFocusReason)
    activation_restore.assert_called_once_with()


def test_frozen_desktop_target_ignores_unrelated_file_history(screenshot_service, qtbot):
    service, main, settings, target = screenshot_service
    settings.source_settings.source_paths = [{"path": "previous-video.mp4"}]
    settings.source_settings.source_path = "previous-video.mp4"
    settings.source_settings.source_last_directory = "unused-history"
    from screph_capture.window_target import WindowHint
    settings.capture_scope_settings.window_hint = WindowHint("win32", "display label refresh", "Class")
    ready = []
    service.screenshot_ready.connect(ready.append)
    assert service.request_screenshot(frozen_target=target)
    qtbot.waitUntil(lambda: bool(ready))


@pytest.mark.parametrize("recording", [False, True])
def test_gui_deletion_releases_warm_desktop_but_preserves_recording(screenshot_service, recording):
    from unittest.mock import Mock
    from screph_capture.desktop_capture_usage import DesktopCaptureUsage
    import time

    service, main, _, _ = screenshot_service
    session = Mock(backend_id="windows-capture-desktop")
    usage = DesktopCaptureUsage(session)
    main.screen_capture_widget = SimpleNamespace(controller=SimpleNamespace(desktop_capture_usage=usage))
    assert service._desktop_usage() is usage
    lease = usage.lease()
    lease.prepare_rect(PhysicalRect(0, 0, 2, 2))
    if not recording:
        lease.release(warm=True)
    delete(service)
    if recording:
        assert usage.snapshot()["users"] == 1
        session.close.assert_not_called()
        lease.close()
    deadline = time.monotonic() + 2
    while usage.snapshot()["closing"]:
        assert time.monotonic() < deadline
        time.sleep(.005)
    session.close.assert_called_once()
    assert not usage.snapshot()["source_owned"]
    assert usage.close()
