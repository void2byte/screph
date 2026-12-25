"""Linux capture routing with synthetic X11 frames; no native screen reads."""

from ui_common.combobox import combo_item_enabled
import builtins
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screph_process import platform_support as platform
from screen_selector.capture.backends import qt_coordinates
from screph_capture import desktop_capture_session
from screph_capture import desktop_targets
from screph_capture import x11_targets
from screph_capture.contracts import CaptureBackendUnavailableError, CaptureTargetUnavailableError, FramePacket, PhysicalRect
from screph_capture.x11_desktop_backend import X11DesktopCaptureBackend
from screen_selector.capture.domain.capture_settings import CaptureScopeSettings, SourceSettings
from screph_capture.window_target import WindowHint
from screen_selector.capture.ui import capture_recovery_dialog


@pytest.fixture
def x11(monkeypatch):
    monkeypatch.setattr(platform, "current_platform", lambda: "linux")
    monkeypatch.setattr(desktop_targets, "current_platform", lambda: "linux")
    monkeypatch.setattr(qt_coordinates, "current_platform", lambda: "linux")
    monkeypatch.setattr(capture_recovery_dialog, "current_platform", lambda: "linux")
    monkeypatch.setenv("DISPLAY", ":7")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XWAYLAND_DISPLAY", raising=False)


@pytest.fixture
def no_windows_capture_imports(monkeypatch):
    original_import = builtins.__import__
    excluded = {"win32_targets", "wgc_backend", "wgc_desktop_backend", "dxcam_backend", "dxcam_resources"}

    def checked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name.rsplit(".", 1)[-1] in excluded or excluded.intersection(fromlist or ()):
            pytest.fail("Linux capture requested a Windows backend: " + name)
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", checked_import)


def test_linux_capture_is_independent_of_windows_features(x11):
    assert platform.supports_screen_capture()
    assert platform.supports_native_input()
    assert not platform.supports_action_recording()
    assert platform.supports_live_source_capture()
    assert platform.supports_global_hotkeys()
    assert platform.supports_window_capture()
    assert platform.supports_window_tracking()
    for mode in ("active_monitor", "selected_window", "follow_active_window"):
        assert platform.capture_scope_supported(mode)
    assert platform.default_desktop_capture_backend() == "x11"
    assert desktop_capture_session.desktop_backend_factory("x11") is X11DesktopCaptureBackend
    with pytest.raises(CaptureBackendUnavailableError, match="Windows"):
        desktop_capture_session.desktop_backend_factory("windows-capture-desktop")


@pytest.mark.parametrize("wayland_marker", ["WAYLAND_DISPLAY", "XDG_SESSION_TYPE"])
def test_xwayland_never_enables_desktop_capture(x11, monkeypatch, wayland_marker):
    monkeypatch.setenv(wayland_marker, "wayland-0" if wayland_marker == "WAYLAND_DISPLAY" else "wayland")
    assert not platform.is_linux_x11_session()
    assert not platform.supports_screen_capture()
    assert not platform.supports_window_capture()
    assert not platform.supports_window_tracking()
    assert not any(platform.capture_scope_supported(mode) for mode in (
        "active_monitor", "selected_window", "follow_active_window"))
    with pytest.raises(CaptureBackendUnavailableError, match="Wayland"):
        desktop_capture_session.desktop_backend_factory("x11")


def test_headless_linux_rejected_before_any_connection(x11, monkeypatch):
    monkeypatch.delenv("DISPLAY")
    assert not platform.supports_window_capture()
    assert not platform.supports_window_tracking()
    load = Mock(side_effect=AssertionError("must not open display"))
    with pytest.raises(CaptureBackendUnavailableError, match="DISPLAY"):
        x11_targets.enumerate_monitors(connection_factory=load)
    load.assert_not_called()


@pytest.mark.parametrize("session", ["headless", "wayland", "xwayland"])
def test_linux_camera_url_policy_is_independent_of_screen_session(x11, monkeypatch, session):
    if session == "headless":
        monkeypatch.delenv("DISPLAY")
    else:
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        if session == "wayland":
            monkeypatch.delenv("DISPLAY")
    assert platform.supports_live_source_capture()
    assert not platform.supports_screen_capture()


class FakeReader:
    """Pixel source of the desktop backend: every pixel is (1, 2, 3)."""

    closed = False

    def grab(self, rect):
        return bytes([1, 2, 3, 255] * rect.width * rect.height)

    def close(self):
        self.closed = True


def two_monitors(monkeypatch):
    connection = SimpleNamespace(closed=False)
    connection.close = lambda: setattr(connection, "closed", True)
    monkeypatch.setattr(x11_targets, "monitors", lambda _x11: [
        ("DP-1", (-2, 0, 2, 2), False), ("HDMI-1", (0, 0, 4, 2), True)])
    return connection


def test_x11_targets_keep_exact_geometry_identity_and_name_the_primary(x11, monkeypatch):
    native = two_monitors(monkeypatch)
    monitors = x11_targets.enumerate_monitors(connection_factory=lambda: native)
    assert native.closed
    assert [item.rect for item in monitors] == [PhysicalRect(-2, 0, 2, 2), PhysicalRect(0, 0, 4, 2)]
    assert [item.primary for item in monitors] == [False, True]
    assert monitors[0].device_name == "x11::7:-2,0,2,2"  # saved projects hold this form
    monkeypatch.setattr(x11_targets, "enumerate_monitors", lambda: list(reversed(monitors)))
    assert desktop_targets.get_monitor_by_device_name(monitors[0].device_name) == monitors[0]
    with pytest.raises(CaptureTargetUnavailableError, match="заново"):
        desktop_targets.get_monitor_by_device_name("x11::7:stale")


def test_x11_packet_is_owned_opaque_and_geometry_changes_fail(x11, monkeypatch):
    native = FakeReader()
    connection = two_monitors(monkeypatch)
    monitor = x11_targets.enumerate_monitors(connection_factory=lambda: connection)[0]
    monkeypatch.setattr(desktop_targets, "get_monitor_by_device_name", lambda _name: monitor)
    backend = X11DesktopCaptureBackend(reader_factory=lambda: native)
    try:
        frame = backend.capture_rect(monitor.rect, source_kind="monitor", source_id=monitor.device_name)
        assert frame.pixels == bytes([1, 2, 3, 255] * 4)
        assert frame.source_id == monitor.device_name
        monkeypatch.setattr(desktop_targets, "get_monitor_by_device_name", lambda _name: replace(monitor, rect=PhysicalRect(-2, 0, 3, 2)))
        with pytest.raises(CaptureTargetUnavailableError, match="Геометрия"):
            backend.capture_rect(monitor.rect, source_kind="monitor", source_id=monitor.device_name)
    finally:
        backend.close()
    assert native.closed


def test_linux_single_shot_monitor_has_no_win32_foreground_probe(x11, monkeypatch, no_windows_capture_imports):
    from screen_selector.capture.application import single_shot_capture as module
    monitor = x11_targets.X11MonitorInfo("x11::7:-2,0,2,2", PhysicalRect(-2, 0, 2, 2))
    monkeypatch.setattr(desktop_targets, "get_monitor_by_device_name", lambda _name: monitor)
    settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
                               capture_scope_settings=CaptureScopeSettings(mode="selected_monitor", monitor_device_name=monitor.device_name))
    snapshot = module.freeze_screenshot_target(settings, None).poll()
    assert snapshot.backend_id == "x11"
    assert snapshot.target.rect == monitor.rect
    module.validate_screenshot_target(snapshot)
    settings.capture_scope_settings.mode = "selected_window"
    with pytest.raises(CaptureTargetUnavailableError, match="не поддерживается|Сеанс окна"):
        module.freeze_screenshot_target(settings, None)


def test_linux_runtime_snapshot_uses_x11(x11):
    from screen_selector.capture.application.source_resolver import CaptureSourceSnapshotService
    settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
                               capture_scope_settings=CaptureScopeSettings())
    service = CaptureSourceSnapshotService(frame_manager=SimpleNamespace(has_external_source=lambda: False),
        capture_settings=settings, capture_region_provider=lambda: PhysicalRect(-2, 0, 2, 2))
    assert service.snapshot_current().details["backend_id"] == "x11"


def test_linux_scope_controls_enable_x11_windows_without_binding_saved_hint(x11, qtbot):
    from screen_selector.capture.ui.scope_picker import CaptureScopePicker
    from screen_selector.capture.ui.mode_catalog import populate_recording_strategy_combo
    from PySide6.QtWidgets import QComboBox
    picker = CaptureScopePicker()
    qtbot.addWidget(picker)
    for mode in ("active_monitor", "selected_window", "follow_active_window"):
        assert combo_item_enabled(picker.scope_combo, picker.scope_combo.findData(mode)) == platform.capture_scope_supported(mode)
    settings = CaptureScopeSettings(mode="selected_window", window_hint=WindowHint("x11", "saved", "Class"))
    picker.set_settings(settings)
    assert picker.get_settings().window_hint == settings.window_hint
    strategy = QComboBox()
    qtbot.addWidget(strategy)
    populate_recording_strategy_combo(strategy, lambda value: value, "action_sequence")
    assert strategy.currentData() == "action_sequence"
    assert not combo_item_enabled(strategy, strategy.currentIndex())


def test_linux_recovery_does_not_offer_windows_backend(x11, qtbot):
    from screen_selector.capture.ui.capture_recovery_dialog import CaptureRecoveryDialog
    dialog = CaptureRecoveryDialog("failed", "x11")
    qtbot.addWidget(dialog)
    assert dialog.alternative_button is None


def test_linux_selected_monitor_reaches_native_processor_without_window_probe(x11, qtbot, monkeypatch, no_windows_capture_imports):
    from screen_selector.capture.modes import native_capture_processor as module

    monitor = x11_targets.X11MonitorInfo("x11::7:-2,0,2,2", PhysicalRect(-2, 0, 2, 2))
    monkeypatch.setattr(module, "get_monitor_by_device_name", lambda _name: monitor)
    frame = FramePacket(1, 123, 2, 2, 8, bytes([1, 2, 3, 255] * 4), "monitor", monitor.device_name)
    session = Mock(backend_id="x11")
    session.prepare_rect.return_value = True
    session.capture_rect.return_value = frame
    settings = SimpleNamespace(capture_scope_settings=CaptureScopeSettings(
        mode="selected_monitor", monitor_device_name=monitor.device_name,
    ))
    processor = module.NativeCaptureProcessor(capture_settings=settings, desktop_session=session)
    try:
        assert processor.window_capture_session is None
        assert processor.prepare_capture()
        session.prepare_rect.assert_called_once_with(monitor.rect, source_kind="monitor", source_id=monitor.device_name)
        image = processor.capture_single_frame()
        assert image.size().width() == 2 and image.size().height() == 2
        context = processor.get_last_frame_context()
        assert context["capture_origin"] == {"x": -2, "y": 0}
        assert context["capture_target"]["monitor_device_name"] == monitor.device_name
        assert context["device_pixel_ratio"] == 1.0
    finally:
        processor.cleanup()
        processor.deleteLater()


def test_linux_region_rejects_qt_scaling_instead_of_guessing_physical_pixels(x11):
    from PySide6.QtCore import QRect

    screen = SimpleNamespace(geometry=lambda: QRect(0, 0, 10, 10), devicePixelRatio=lambda: 2.0)
    with pytest.raises(CaptureTargetUnavailableError, match="монитор целиком"):
        qt_coordinates.qt_logical_rect_to_physical(QRect(0, 0, 3, 3), screens=[screen])
    screen.devicePixelRatio = lambda: 1.0
    assert qt_coordinates.qt_logical_rect_to_physical(QRect(0, 0, 3, 3), screens=[screen]) == PhysicalRect(0, 0, 3, 3)


def test_linux_explicit_windows_screenshot_backend_is_rejected_before_target_probe(x11, monkeypatch):
    from screen_selector.capture.application import single_shot_capture as module

    probe = Mock(side_effect=AssertionError("must not resolve target"))
    monkeypatch.setattr(desktop_targets, "get_monitor_by_device_name", probe)
    settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
        capture_scope_settings=CaptureScopeSettings(mode="selected_monitor", monitor_device_name="saved"))
    with pytest.raises(CaptureBackendUnavailableError, match="Windows"):
        module.freeze_screenshot_target(settings, None, "windows-capture-desktop")
    probe.assert_not_called()


def test_x11_source_controls_keep_screen_live_and_disable_windows_recording(x11, qtbot, monkeypatch, tmp_path):
    from screen_selector.capture.ui import capture_source_panel as module
    from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore

    monkeypatch.setattr(module, "MediaSourceHistoryStore", lambda: MediaSourceHistoryStore(tmp_path / "history.json"))
    panel = module.CaptureSourcePanel()
    qtbot.addWidget(panel)
    panel.set_source_type("screen")
    assert combo_item_enabled(panel.source_type_combo, panel.source_type_combo.findData("screen"))
    assert not panel.recording_strategy_combo.isHidden()
    assert not panel.scope_picker.isHidden()
    assert panel.action_cv_delegate_chk.isHidden() and panel.action_cv_run_btn.isHidden()
    assert panel.demonstration_help_button.isHidden()
    assert panel.recording_strategy_combo.findData("action_sequence") == -1
    panel.set_recording_strategy("action_sequence")
    panel.retranslate_ui()
    assert panel.current_recording_strategy() == "action_sequence"
    assert not combo_item_enabled(panel.recording_strategy_combo, panel.recording_strategy_combo.currentIndex())
    panel.set_source_type("camera")
    panel.set_stream_state("stopped")
    assert panel.start_stream_btn.isEnabled()
    assert panel.auto_start_stream_chk.isEnabled()
    assert not panel.source_status_label.text()
    panel.set_source_type("media_files")
    assert not panel.source_status_label.text()


def test_wayland_unavailability_uses_static_capture_translation_and_refreshes_source_status(x11, qtbot, monkeypatch, qapp, tmp_path):
    from PySide6.QtCore import QTranslator
    from screen_selector.capture import platform_messages
    from screen_selector.capture.ui import capture_source_panel as module
    from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore

    class Translator(QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, source_text, disambiguation=None, n=-1):
            if context == "CapturePlatformAvailability":
                return "translated: " + source_text
            return ""

    monkeypatch.setenv("XDG_SESSION_TYPE", "  WAYLAND  ")
    monkeypatch.setattr(module, "MediaSourceHistoryStore", lambda: MediaSourceHistoryStore(tmp_path / "history.json"))
    panel = module.CaptureSourcePanel()
    qtbot.addWidget(panel)
    panel.set_source_type("screen")
    assert "Wayland" in panel.source_status_label.text()
    translator = Translator()
    assert qapp.installTranslator(translator)
    try:
        panel.retranslate_ui()
        expected = "translated: " + platform.screen_capture_unavailable_reason()
        assert platform_messages.screen_capture_unavailable_message() == expected
        assert panel.source_status_label.text() == expected
    finally:
        qapp.removeTranslator(translator)


@pytest.mark.parametrize("source_type", ["camera", "stream"])
def test_unsupported_live_sources_reject_before_process_timer_or_frame_changes(x11, qtbot, monkeypatch, tmp_path, source_type):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtGui import QColor, QPixmap
    from screen_selector.capture.application.source_controller import SourceController
    from screen_selector.capture.domain import frame_manager as manager_module
    from screen_selector.capture.domain.frame_store import AdaptiveFrameBudget, CapturedFrameStore, MiB

    # This fixture needs one accepted frame before it exercises source rejection.
    memory = SimpleNamespace(total=4096 * MiB, available=2048 * MiB)
    budget = AdaptiveFrameBudget(sample=lambda: memory)
    monkeypatch.setattr(manager_module, "CapturedFrameStore", lambda: CapturedFrameStore(budget=budget))

    class Settings(QObject):
        fps_changed = Signal(int)
        source_settings_changed = Signal(object)
        fps = 30

        def __init__(self):
            super().__init__()
            self.source_settings = SourceSettings(source_type=source_type, stream_url="rtsp://unopened.invalid/live")
            self.buffer_settings = SimpleNamespace(size_mb=16)

    monkeypatch.setattr(platform, "current_platform", lambda: "macos")
    monkeypatch.setattr(manager_module, "get_runtime_file", lambda *_parts: tmp_path)
    settings = Settings()
    manager = manager_module.FrameManager()
    frame = QPixmap(2, 2)
    frame.fill(QColor("red"))
    manager.add_frame(frame)
    controller = SourceController(manager, settings)
    start = Mock(side_effect=AssertionError("must not start native process"))
    monkeypatch.setattr(controller._live, "start", start)
    errors, statuses = [], []
    controller.error_occurred.connect(errors.append)
    controller.source_status_changed.connect(statuses.append)
    try:
        assert not controller.start_live_source()
        start.assert_not_called()
        assert len(errors) == 1 and errors == statuses
        assert "Windows и Linux" in errors[0]
        assert controller.stream_state == "stopped"
        assert controller._live_request is None and controller._live_generation == 0
        assert not controller._capture_timer.isActive()
        assert manager.get_frame_count() == 1
        assert manager.get_frame(0).toImage() == frame.toImage()
        assert controller._live.snapshot()["process_count"] == 0
    finally:
        controller.cleanup()
        controller.deleteLater()
        manager.deleteLater()
        settings.deleteLater()
