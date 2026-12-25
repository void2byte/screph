"""Production async consumer contracts, with synthetic native owners only."""
from dataclasses import replace
import os
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QTimer

from screen_selector.capture.application import single_shot_capture as shots
from screph_capture import window_provider_factory as factory
from screph_capture.window_capture_usage import WindowCaptureUsage
from screph_capture.contracts import CaptureTargetUnavailableError, PhysicalRect
from screph_capture import desktop_targets
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings, SourceSettings
from screen_selector.capture.modes import native_capture_processor as native_module
from window_capture_test_support import session_factory


@pytest.fixture
def synthetic_x11_picker_session(monkeypatch):
    """Declare the fake provider's session; no native display is opened."""
    monkeypatch.setenv("DISPLAY", ":synthetic-window-picker")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)


@pytest.fixture
def consumers(monkeypatch, session_factory):
    processors = []
    monkeypatch.setattr(native_module, "supports_screen_capture", lambda: True)
    monkeypatch.setattr(native_module, "capture_scope_supported", lambda _mode: True)
    monkeypatch.setattr(shots, "supports_screen_capture", lambda: True)
    monkeypatch.setattr(shots, "capture_scope_supported", lambda _mode: True)

    def create(provider="x11", mode="selected_window", *, selected=True, reuse=False):
        session, native = session_factory(provider, selected=selected)
        settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
            capture_scope_settings=CaptureScopeSettings(mode=mode, window_hint=native.window.hint))
        desktop = Mock(backend_id="synthetic-desktop")
        desktop.prepare_rect.return_value = True
        usage = WindowCaptureUsage(session)
        processor = native_module.NativeCaptureProcessor(capture_settings=settings,
            window_session=session, window_usage=usage, desktop_session=desktop,
            reuse_latest_window_frame=reuse)
        processors.append(processor)
        return processor, settings, session, native, usage, desktop

    yield create
    for processor in processors:
        processor.cleanup()
        processor.deleteLater()


def read_frame(processor, qtbot):
    frames = []
    def ready():
        frame = processor.capture_single_frame()
        if frame is not None:
            frames.append(frame)
            return True
        return False
    qtbot.waitUntil(ready)
    return frames[-1]


def freeze(settings, session, qtbot):
    preparation = shots.freeze_screenshot_target(settings, None, window_session=session)
    targets = []
    def ready():
        target = preparation.poll()
        if target is not None:
            targets.append(target)
            return True
        return False
    qtbot.waitUntil(ready)
    return targets[-1]


@pytest.mark.parametrize("provider", ["win32", "x11"])
def test_window_prepare_and_capture_are_nonblocking_and_describe_the_same_pixels(consumers, qtbot, provider):
    processor, _, session, native, _, _ = consumers(provider)
    native.capture_release = threading.Event()
    assert not processor.prepare_capture()
    qtbot.waitUntil(native.capture_entered.is_set)
    heartbeats = []
    QTimer.singleShot(0, lambda: heartbeats.append(1))
    assert processor.capture_single_frame() is None
    qtbot.waitUntil(lambda: bool(heartbeats))
    native.windows = (replace(native.window, rect=PhysicalRect(-700, 80, 5, 4), geometry_revision=2),)
    native.capture_release.set()
    frame = read_frame(processor, qtbot)
    context = processor.get_last_frame_context()
    target = context["capture_target"]
    assert frame.width() == 5 and frame.height() == 4
    assert target["rect"] == {"x": -700, "y": 80, "w": 5, "h": 4}
    assert target["window_hint"] == native.window.hint.to_dict()
    assert target["provider"] == provider and target["source_id"] == native.window.reference.source_id
    assert target["geometry_revision"] == 2 and target["sequence"] > 0 and target["captured_at_ns"] > 0
    assert context["capture_origin"] == {"x": -700, "y": 80}
    assert "window_hwnd" not in target and "window_reference" not in target
    assert all(call[1] != threading.get_ident() for call in native.calls)
    assert session.snapshot()["selected_reference"] == native.window.reference


def test_selection_edit_discards_inflight_old_pixels(consumers, qtbot):
    processor, _, session, native, _, _ = consumers()
    native.capture_release = threading.Event()
    processor.prepare_capture()
    qtbot.waitUntil(native.capture_entered.is_set)
    other = native.make_window(native_id=321, title="Other")
    native.windows += (other,)
    ticket = session.select(other.reference)
    native.capture_release.set()
    qtbot.waitUntil(lambda: ticket.done)
    frame = read_frame(processor, qtbot)
    assert frame is not None
    assert processor.get_last_frame_context()["capture_target"]["source_id"] == other.reference.source_id


def test_saved_hint_is_unbound_until_explicit_choice(consumers):
    processor, settings, session, native, _, _ = consumers(selected=False)
    assert settings.capture_scope_settings.window_hint == native.window.hint
    with pytest.raises(CaptureTargetUnavailableError, match="Выберите окно"):
        processor.prepare_capture()
    assert session.snapshot()["selected_reference"] is None


def test_follow_own_focus_keeps_live_claim_then_death_requires_new_observation(consumers, qtbot):
    processor, _, session, native, _, _ = consumers(mode="follow_active_window", selected=False)
    read_frame(processor, qtbot)
    reference = native.window.reference
    native.foreground = native.make_window(process_id=os.getpid())
    read_frame(processor, qtbot)
    assert session.snapshot()["selected_reference"] == reference
    native.windows = ()
    qtbot.waitUntil(lambda: session.snapshot()["selected_reference"] is None
                    or (processor.capture_single_frame() is None
                        and session.snapshot()["selected_reference"] is None))
    assert session.snapshot()["selected_reference"] is None
    # A same-title new lifetime is unavailable while only Screph is observed.
    replacement = native.make_window(title=native.window.title, native_id=reference.native_id)
    native.windows = (replacement,)
    assert processor.capture_single_frame() is None
    assert session.snapshot()["selected_reference"] is None
    native.foreground = replacement
    read_frame(processor, qtbot)
    assert session.snapshot()["selected_reference"] == replacement.reference


def test_active_monitor_uses_window_physical_rect_without_qt_coordinates(consumers, qtbot, monkeypatch):
    processor, _, _, native, _, desktop = consumers(mode="active_monitor", selected=False)
    calls = []
    monitor = SimpleNamespace(rect=PhysicalRect(-800, 0, 800, 600), device_name="physical-monitor")
    monkeypatch.setattr(native_module, "get_monitor_for_physical_rect",
                        lambda rect: (calls.append(rect), monitor)[1])
    qtbot.waitUntil(lambda: processor.prepare_capture())
    assert calls[-1] == native.window.rect
    desktop.prepare_rect.assert_called_with(monitor.rect, source_kind="monitor", source_id=monitor.device_name)


@pytest.mark.parametrize("provider", ["win32", "x11"])
def test_stop_suspends_nonblocking_and_resume_keeps_same_claim(consumers, qtbot, provider):
    processor, _, session, native, usage, _ = consumers(provider)
    read_frame(processor, qtbot)
    reference = session.snapshot()["selected_reference"]
    native.suspend_release = threading.Event()
    processor.stop_capture()
    assert usage.snapshot()["users"] == 0 and usage.snapshot()["suspend_pending"]
    qtbot.waitUntil(native.suspend_entered.is_set)
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(1))
    assert processor.capture_single_frame() is None
    qtbot.waitUntil(lambda: bool(ticks))
    native.suspend_release.set()
    read_frame(processor, qtbot)
    assert session.snapshot()["selected_reference"] == reference
    assert [call[0] for call in native.calls].count("open") == 1
    assert [call[0] for call in native.calls].index("suspend") < len(native.calls) - 1


def test_window_single_shot_release_does_not_suspend_an_active_recording(consumers, qtbot):
    processor, settings, session, native, usage, _ = consumers()
    read_frame(processor, qtbot)
    job = shots.SingleShotCapture(freeze(settings, session, qtbot), window_session=session, window_usage=usage)
    job.start()
    qtbot.waitUntil(job.done.is_set)
    assert job.error is None and job.frame is not None and job.released.is_set()
    assert not native.suspend_entered.is_set()
    assert usage.snapshot()["users"] == 1
    processor.stop_capture()
    qtbot.waitUntil(native.suspend_entered.is_set)
    qtbot.waitUntil(lambda: not usage.snapshot()["suspend_pending"])
    assert session.snapshot()["state"] == "active" and not native.closed


def test_window_single_shot_waits_for_suspend_ack_and_keeps_native_timestamp(consumers, qtbot):
    _, settings, session, native, usage, _ = consumers()
    native.captured_at_ns = 123456
    native.suspend_release = threading.Event()
    job = shots.SingleShotCapture(freeze(settings, session, qtbot), window_session=session, window_usage=usage)
    job.start()
    qtbot.waitUntil(native.suspend_entered.is_set)
    assert not job.done.is_set() and not job.released.is_set()
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(1))
    qtbot.waitUntil(lambda: bool(ticks))
    native.suspend_release.set()
    qtbot.waitUntil(job.done.is_set)
    assert job.error is None and job.released.is_set() and not native.closed
    assert job.context["capture_target"]["captured_at_ns"] == native.captured_at_ns
    assert job.frame.captured_at_ns == native.captured_at_ns


def test_failed_idle_suspension_does_not_report_success_or_free_owner_without_proof(consumers, qtbot, monkeypatch):
    monkeypatch.setattr(shots, "_NATIVE_OWNER", None)
    _, settings, session, native, usage, _ = consumers()
    native.suspend_failure = True
    native.close_complete = False
    job = shots.SingleShotCapture(freeze(settings, session, qtbot), window_session=session, window_usage=usage)
    job.start()
    qtbot.waitUntil(job.done.is_set)
    assert job.error is not None and job.frame is None and job.cleanup_exhausted, session.snapshot()
    assert not job.released.is_set() and usage.snapshot()["suspend_error"] == "window_suspend_failed"
    assert shots.single_shot_availability_error()
    native.close_complete = True
    session.request_close()
    session.retry_cleanup()
    qtbot.waitUntil(lambda: session.snapshot()["cleanup_complete"] is True
                    and session.snapshot()["thread_alive"] is False)
    assert shots.single_shot_availability_error() == "" and job.released.is_set()


def test_last_release_is_idempotent_and_queued_before_new_capture(session_factory, qtbot):
    session, native = session_factory(selected=True)
    usage = WindowCaptureUsage(session)
    one, two = usage.acquire(), usage.acquire()
    assert usage.release(one) is None
    assert usage.release(one) is None
    ticket = usage.release(two)
    third = usage.acquire()
    capture = session.capture()
    qtbot.waitUntil(lambda: ticket.done and capture.done)
    names = [call[0] for call in native.calls]
    assert names.index("suspend") < names.index("capture")
    usage.release(third)


@pytest.mark.parametrize("platform,session_kind,display,expected", [
    ("windows", "", "", "win32"), ("linux", "x11", ":7", "x11"),
    ("linux", "wayland", ":7", "unavailable"), ("linux", "x11", "", "unavailable"),
    ("macos", "", "", "unavailable"),
])
def test_factory_is_inert_and_selects_only_trusted_native_profile(monkeypatch, qtbot, platform, session_kind, display, expected):
    from screph_process import platform_support
    from window_capture_test_support import FakeWindowProvider
    monkeypatch.setattr(factory, "current_platform", lambda: platform)
    monkeypatch.setattr(platform_support, "current_platform", lambda: platform)
    monkeypatch.setenv("XDG_SESSION_TYPE", session_kind)
    monkeypatch.setenv("DISPLAY", display)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    calls = []
    def native(kind):
        calls.append((kind, threading.get_ident()))
        return FakeWindowProvider(kind)
    monkeypatch.setattr(factory, "_win32_provider", lambda: native("win32"))
    monkeypatch.setattr(factory, "_x11_provider", lambda: native("x11"))
    session = factory.create_window_capture_session()
    assert calls == [] and not session.snapshot()["thread_alive"]
    ticket = session.open()
    qtbot.waitUntil(lambda: ticket.done)
    if expected == "unavailable":
        assert ticket.poll().error_code == "window_platform_unavailable" and calls == []
    else:
        assert ticket.poll().ok and calls == [(expected, calls[0][1])]
        assert calls[0][1] != threading.get_ident()
    session.request_close()
    qtbot.waitUntil(lambda: session.snapshot()["cleanup_complete"] is True
                    and session.snapshot()["thread_alive"] is False)


def test_physical_monitor_choice_uses_native_intersection(monkeypatch):
    left = SimpleNamespace(rect=PhysicalRect(-800, 0, 800, 600), device_name="left")
    right = SimpleNamespace(rect=PhysicalRect(0, 0, 1000, 600), device_name="right")
    monkeypatch.setattr(desktop_targets, "enumerate_monitors", lambda: [left, right])
    assert desktop_targets.get_monitor_for_physical_rect(PhysicalRect(-100, 50, 400, 200)) is right
    with pytest.raises(CaptureTargetUnavailableError):
        desktop_targets.get_monitor_for_physical_rect(PhysicalRect(3000, 0, 10, 10))


@pytest.mark.parametrize("auto_apply", [False, True])
@pytest.mark.usefixtures("synthetic_x11_picker_session")
def test_editor_explicit_choice_applies_after_scope_transition(session_factory, qtbot, monkeypatch, request, auto_apply):
    from PySide6.QtCore import QObject
    from shiboken6 import delete, isValid
    from screen_selector.capture.controller import ScreenCaptureController
    from screen_selector.capture.domain.capture_settings import CaptureSettings
    from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget
    from screen_selector.capture.settings import capture_strategy_settings

    class SettingsManager:
        def get_setting(self, _key, default=None, **_options):
            return default
        def set_setting(self, _key, _value):
            return True

    monkeypatch.setattr(capture_strategy_settings, "enumerate_monitors", lambda: [])
    session, native = session_factory(selected=True)
    other = native.make_window(native_id=321, title="Chosen")
    native.windows += (other,)
    owner = QObject()
    settings = CaptureSettings(owner, settings_manager=SettingsManager())
    owner.model = SimpleNamespace(capture_settings=settings)
    owner.window_capture_session = session
    owner._window_scope_mode = "selected_region"
    owner._explicit_window_selection_revision = None
    owner.view = SimpleNamespace(set_capture_scope_settings=lambda _settings: None)
    owner.confirm_window_selection = lambda window: ScreenCaptureController.confirm_window_selection(owner, window)
    settings.capture_scope_settings_changed.connect(
        lambda scope: ScreenCaptureController._on_capture_scope_settings_updated(owner, scope))
    editor = CaptureSettingsEditorWidget(settings, auto_apply=auto_apply)
    if auto_apply:
        qtbot.addWidget(editor)
    else:
        # This case explicitly destroys the editor before the pending request
        # completes. Give it one cleanup owner instead of pytest-qt plus delete.
        request.addfinalizer(lambda: delete(editor) if isValid(editor) else None)
    picker = editor.capture_scope_settings
    picker.scope_combo.setCurrentIndex(picker.scope_combo.findData("selected_window"))
    picker.refresh_windows()
    qtbot.waitUntil(lambda: not picker.window_catalogue.loading)
    index = next(index for index in range(picker.window_combo.count())
                 if getattr(picker.window_combo.itemData(index), "reference", None) == other.reference)
    picker.window_combo.setCurrentIndex(index)
    assert getattr(picker.window_combo.currentData(), "reference", None) == other.reference
    if not auto_apply:
        assert session.snapshot()["selected_reference"] == native.window.reference
        assert settings.capture_scope_settings.mode == "selected_region"
        # Apply may destroy its editor immediately; the accepted request belongs
        # to the controller/session, and its descriptive hint is already saved.
        native.capture_release = threading.Event()
        session.capture()
        qtbot.waitUntil(native.capture_entered.is_set)
        editor.apply_settings()
        assert settings.capture_scope_settings.window_hint == other.hint
        delete(editor)
        assert not isValid(editor)
        native.capture_release.set()
    qtbot.waitUntil(lambda: session.snapshot()["selected_reference"] == other.reference)
    qtbot.waitUntil(lambda: settings.capture_scope_settings.window_hint == other.hint)
    assert settings.capture_scope_settings.mode == "selected_window"
    assert settings.capture_scope_settings.window_hint == other.hint
    owner.deleteLater()


@pytest.mark.usefixtures("synthetic_x11_picker_session")
def test_transactional_picker_cancel_does_not_change_live_selection(session_factory, qtbot):
    from screen_selector.capture.settings.capture_strategy_settings import CaptureScopeSettingsWidget
    session, native = session_factory(selected=True)
    other = native.make_window(native_id=321)
    native.windows += (other,)
    picker = CaptureScopeSettingsWidget(window_session=session, transactional=True)
    qtbot.addWidget(picker)
    settings = CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint)
    picker.set_settings(settings)
    picker.refresh_windows()
    qtbot.waitUntil(lambda: not picker.window_catalogue.loading)
    picker.window_combo.setCurrentIndex(2)
    assert picker.get_settings().window_hint == other.hint
    assert session.snapshot()["selected_reference"] == native.window.reference
    picker.set_settings(settings)
    assert picker.window_choice_to_apply() == (False, None)
    assert session.snapshot()["selected_reference"] == native.window.reference


@pytest.mark.parametrize("change", ["selection", "epoch"])
@pytest.mark.usefixtures("synthetic_x11_picker_session")
def test_transactional_picker_rejects_concurrent_revision_or_epoch_change(session_factory, qtbot, change):
    from screen_selector.capture.settings.capture_strategy_settings import CaptureScopeSettingsWidget
    session, native = session_factory(selected=True)
    other = native.make_window(native_id=321)
    native.windows += (other,)
    picker = CaptureScopeSettingsWidget(window_session=session, transactional=True)
    qtbot.addWidget(picker)
    picker.set_settings(CaptureScopeSettings(mode="selected_window", window_hint=native.window.hint))
    picker.refresh_windows()
    qtbot.waitUntil(lambda: not picker.window_catalogue.loading)
    picker.window_combo.setCurrentIndex(2)
    if change == "selection":
        ticket = session.select(native.window.reference)
    else:
        native.suspend_failure = True
        failed = session.suspend_capture()
        qtbot.waitUntil(lambda: failed.done)
        qtbot.waitUntil(lambda: session.snapshot()["cleanup_complete"] is True
                        and session.snapshot()["thread_alive"] is False)
        native.suspend_failure = False
        ticket = session.reopen()
    qtbot.waitUntil(lambda: ticket.done)
    with pytest.raises(CaptureTargetUnavailableError, match="Выбор окна изменился"):
        picker.window_choice_to_apply()
    assert session.snapshot()["selected_reference"] != other.reference


def test_permanent_poll_error_releases_acquisition_without_waiting_for_action(consumers, qtbot):
    processor, _, _, native, usage, _ = consumers()
    qtbot.waitUntil(lambda: processor.prepare_capture())
    native.windows = ()
    qtbot.waitUntil(lambda: usage.snapshot()["users"] == 0)
    qtbot.waitUntil(native.suspend_entered.is_set)
    assert not processor._window_timer.isActive()
