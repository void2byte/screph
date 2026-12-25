from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, QCoreApplication, QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget
from shiboken6 import isValid

import screen_selector.tray.app as tray_module
import screen_selector.selector.app as selector_module
from screen_selector.selector.application.recording_control import (
    RecordingControlResult, RecordingState,
)
from screen_selector.selector.ui.shell import main_window_events as window_events

from screen_selector.tray.app import ScreenSelectorTrayApp


class _Window(QObject):
    def __init__(self):
        super().__init__()
        self.calls = []

    def on_selector_window_changed(self, selector):
        self.calls.append(("selector_window_changed", selector))

    def open_general_settings(self):
        self.calls.append("open_general_settings")

    def isMinimized(self):
        return False

    def show(self):
        self.calls.append("show")

    def raise_(self):
        self.calls.append("raise")

    def activateWindow(self):
        self.calls.append("activate")


def test_project_settings_opens_general_settings_in_management_window():
    management = _Window()
    selector = _Window()
    tray = SimpleNamespace(
        management_window=management,
        selector_window=selector,
        tr=lambda text: text,
        show_notification=lambda *args: None,
    )

    ScreenSelectorTrayApp.show_main_management_window(tray)

    assert management.calls == [
        "open_general_settings",
        "show",
        "raise",
        "activate",
    ]
    assert selector.calls == []


def test_selector_window_attachment_does_not_replace_management_window():
    management = _Window()
    selector = _Window()
    tray = SimpleNamespace(
        management_window=management,
        selector_window=None,
        _selector_destroyed_connection=None,
        _recording_status_timer=Mock(),
        refresh_recording_state=Mock(),
        _on_selector_destroyed=Mock(),
        _attach_selector_events=Mock(),
        paired_close=Mock(),
        translation_manager=SimpleNamespace(
            get_current_language=lambda: "ru_RU",
            default_language="ru_RU",
        ),
    )

    try:
        ScreenSelectorTrayApp.set_selector_window(tray, selector)

        assert tray.management_window is management
        assert tray.selector_window is selector
        assert management.calls == [("selector_window_changed", selector)]
        # Closing one window of the pair can ask about the other one.
        tray.paired_close.watch.assert_called_with(selector)
    finally:
        # This double has no fixture cleanup; detach while senders are alive.
        ScreenSelectorTrayApp.set_selector_window(tray, None)


def test_management_window_refreshes_created_program_mode_page_on_attachment():
    from gui.main_window import MainWindow

    refresh_calls = []
    settings_page = SimpleNamespace(
        refresh_program_mode_runtime=lambda: refresh_calls.append("refresh")
    )
    management = SimpleNamespace(
        _page_widget_for_attr=lambda attr, *, create: (
            settings_page if attr == "settings_tab" and create is False else None
        )
    )

    MainWindow.on_selector_window_changed(management, object())

    assert refresh_calls == ["refresh"]


class _Hotkeys(QObject):
    """Keep OS-global keyboard registration outside these window tests."""
    hotkey_triggered = Signal(str)
    request_finished = Signal(object)
    status_changed = Signal(str, str)
    cleanup_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.callbacks = {}
        self.stop = Mock(side_effect=lambda: self.callbacks.clear())
        self.requests = []
        self.hold_requests = False

    @property
    def readiness(self):
        return "ready" if self.callbacks else "closed"

    error_code = ""

    def request_bindings(self, bindings):
        from screen_selector.tray.hotkey_protocol import HotkeyProtocolError, validate_bindings
        from screen_selector.tray.hotkey_session import HotkeyRequestResult, HotkeyRequestTicket
        identity = len(self.requests) + 1
        ticket = HotkeyRequestTicket(identity, identity, 0)
        self.requests.append((ticket, bindings))
        try:
            validate_bindings({action: value[0] for action, value in bindings.items()})
        except HotkeyProtocolError as exc:
            ticket._complete(HotkeyRequestResult(identity, identity, error_code=exc.code))
        else:
            if not self.hold_requests:
                self.callbacks = {name: callback for name, callback in bindings.values()}
                ticket._complete(HotkeyRequestResult(identity, identity, "ready"))
        return ticket

    def acknowledge(self, *, error_code=""):
        from screen_selector.tray.hotkey_session import HotkeyRequestResult
        ticket, bindings = self.requests[-1]
        if not error_code:
            self.callbacks = {name: callback for name, callback in bindings.values()}
        ticket._complete(HotkeyRequestResult(ticket.request_id, ticket.generation, "ready", error_code))
        self.request_finished.emit(ticket)

    def cleanup_snapshot(self):
        return {"complete": True}

    def recover_hotkeys(self):
        return None


class _Translation(QObject):
    language_changed = Signal(str)
    default_language = "ru_RU"

    def get_current_language(self):
        return self.default_language

    def get_available_languages(self):
        return [("Русский", "ru_RU")]

    def create_language_selection_widget(self, parent, _kind, *, title):
        return QMenu(title, parent)


class _TrayIcon(QObject):
    activated = Signal(object)
    messageClicked = Signal()
    ActivationReason = QSystemTrayIcon.ActivationReason
    MessageIcon = QSystemTrayIcon.MessageIcon

    @staticmethod
    def isSystemTrayAvailable():
        return True

    @staticmethod
    def supportsMessages():
        return True

    def __init__(self):
        super().__init__()
        for name in ("setIcon", "setContextMenu", "setToolTip", "showMessage", "show", "hide"):
            setattr(self, name, Mock())


class _Shutdown(QObject):
    shutdown_started = Signal()
    quit_admission_in_progress = False
    enable_last_window_exit = staticmethod(lambda: None)


class _Selector(QWidget):
    def __init__(self, state=RecordingState.IDLE):
        super().__init__()
        self.state = state
        self.toggle_capture_recording = Mock()
        self.stop_capture_recording = Mock(side_effect=self._stop)

    def recording_state(self):
        return self.state

    def _stop(self):
        self.state = RecordingState.IDLE
        return RecordingControlResult(True, "stopped", self.state)


@pytest.fixture
def tray(qtbot, monkeypatch, tmp_path, request):
    if getattr(request, "param", None) == "linux_x11":
        from screph_process import platform_support
        monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
        monkeypatch.setenv("DISPLAY", ":7")
        monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    translation = _Translation()
    values = {"files.initial_save_dir": str(tmp_path / "manual"), "notifications.show_on_startup": False}
    def save(key, value):
        values[key] = value
        return True
    settings = SimpleNamespace(get_setting=lambda key, default=None, **_: values.get(key, default),
                               set_setting=save)
    from ui_common import application_shutdown
    shutdown = _Shutdown()
    monkeypatch.setattr(application_shutdown, "application_shutdown_barrier", lambda: shutdown)
    monkeypatch.setattr(tray_module, "KeyboardHotkeyManager", _Hotkeys)
    monkeypatch.setattr(tray_module, "QSystemTrayIcon", _TrayIcon)
    monkeypatch.setattr(tray_module, "get_translation_manager", lambda _: translation)
    monkeypatch.setattr(tray_module, "load_app_icon", QIcon)
    monkeypatch.setattr(tray_module, "get_runtime_file", lambda: tmp_path)
    monkeypatch.setattr(tray_module, "ProjectPathService", lambda _: SimpleNamespace(
        autosave_root=tmp_path / "autosave", managed_projects_root=tmp_path / "managed-projects"))
    instance = ScreenSelectorTrayApp(settings, voice_session_runtime=object())
    instance._test_values = values
    try:
        yield instance
    finally:
        instance.cleanup()
        instance.tray_menu.close()
        instance.tray_menu.deleteLater()
        instance.tray_icon.deleteLater()
        instance.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def owned_widgets(qapp):
    """Own explicitly deleted windows without a second pytest-qt close.

    These tests intentionally destroy the C++ widget while keeping the Python
    wrapper to assert identity/isValid. qtbot.addWidget() would later close that
    invalid wrapper again. This owner still cleans up on assertion failures.
    """
    windows = []

    def own(window):
        windows.append(window)
        return window

    try:
        yield own
    finally:
        for window in reversed(windows):
            if isValid(window):
                window.close()
            if isValid(window):
                window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_manual_directory_remains_file_owner_preference_and_startup_is_read_only(tray, tmp_path):
    assert tray.save_dir == str(tmp_path / "managed-projects")
    assert tray.settings_manager.get_setting("files.initial_save_dir") == str(tmp_path / "manual")
    assert not (tmp_path / "manual").exists()  # not a startup mkdir on a user path
    tray.tray_icon.showMessage.assert_not_called()


@pytest.mark.parametrize("route", ["exit", "tray.record", "tray.screenshot", "recent:untrusted.json"])
def test_notification_click_never_executes_an_operation(tray, route, monkeypatch):
    dispatch = Mock()
    monkeypatch.setattr(tray, "_dispatch", dispatch)
    assert tray.show_notification("Result", "Completed", route=route, force=True)
    tray._on_notification_clicked()
    dispatch.assert_not_called()


def test_notification_click_can_open_shared_hotkeys_page(tray, monkeypatch):
    dispatch = Mock()
    monkeypatch.setattr(tray, "_dispatch", dispatch)
    assert tray.show_notification("Keys", "Registration failed", route="hotkeys", severity="warning")
    tray._on_notification_clicked()
    dispatch.assert_called_once_with("hotkeys")


def _apply_shortcut(tray, action_id, sequence):
    draft = tray.shortcut_service.bindings()
    draft[action_id] = sequence
    return tray.shortcut_service.apply(draft)


def test_shared_shortcut_rebind_commits_only_after_ack(tray, monkeypatch):
    manager = tray.hotkey_manager
    manager.hold_requests = True
    before = dict(manager.callbacks)
    assert _apply_shortcut(tray, "tray.screenshot", "Alt+F10") == (True, ())
    pending = tray.shortcut_controller.snapshot()
    assert pending["desired"]["tray.screenshot"] == "Alt+F10"
    assert pending["effective"]["tray.screenshot"] == "Ctrl+Alt+S"
    assert pending["registration_pending"] and manager.callbacks == before
    assert manager.requests[-1][1]["tray.screenshot"][0] == "Alt+F10"
    assert "Ctrl+Alt+S" in tray._actions["tray.screenshot"].text()
    action = Mock()
    monkeypatch.setitem(tray.shortcut_controller._callbacks, "tray.screenshot", action)
    manager.hotkey_triggered.emit("Ctrl+Alt+S")
    action.assert_not_called()
    manager.acknowledge()
    actual = tray.shortcut_controller.snapshot()
    assert actual["effective"]["tray.screenshot"] == "Alt+F10"
    assert not actual["registration_pending"]
    assert "Ctrl+Alt+S" not in manager.callbacks
    assert "Alt+F10" in tray._actions["tray.screenshot"].text()
    manager.hotkey_triggered.emit("Alt+F10")
    action.assert_called_once_with()


def test_failed_shared_rebind_retains_acknowledged_assignment(tray):
    manager = tray.hotkey_manager
    manager.hold_requests = True
    before = dict(manager.callbacks)
    assert _apply_shortcut(tray, "tray.screenshot", "Alt+F10") == (True, ())
    manager.acknowledge(error_code="x11_mapping_unsupported")
    snapshot = tray.shortcut_controller.snapshot()
    assert snapshot["desired"]["tray.screenshot"] == "Alt+F10"
    assert snapshot["effective"]["tray.screenshot"] == "Ctrl+Alt+S"
    assert snapshot["error"] == "x11_mapping_unsupported"
    assert snapshot["status"] == "error" and manager.callbacks == before
    assert "Ctrl+Alt+S" in tray._actions["tray.screenshot"].text()
    assert tray.settings_snapshot()["hotkey_error"] == "x11_mapping_unsupported"
    manager.hold_requests = False
    assert tray.recover_hotkeys()
    assert tray.shortcut_controller.snapshot()["effective"]["tray.screenshot"] == "Alt+F10"


def test_duplicate_global_shortcut_is_rejected_before_os_replacement(tray):
    before = dict(tray.hotkey_manager.callbacks)
    requests = len(tray.hotkey_manager.requests)
    saved, issues = _apply_shortcut(tray, "tray.screenshot", "Ctrl+Alt+R")
    assert not saved and any(issue.reason == "conflict" for issue in issues)
    assert len(tray.hotkey_manager.requests) == requests
    assert tray.hotkey_manager.callbacks == before
    assert tray.shortcut_controller.snapshot()["effective"]["tray.screenshot"] == "Ctrl+Alt+S"


def test_startup_registration_waits_for_ack_with_read_only_snapshots(request, monkeypatch):
    class PendingHotkeys(_Hotkeys):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.hold_requests = True

    monkeypatch.setitem(tray.__wrapped__.__globals__, "_Hotkeys", PendingHotkeys)
    pending_tray = request.getfixturevalue("tray")
    before = dict(pending_tray._test_values)
    snapshot = pending_tray.shortcut_controller.snapshot()
    assert snapshot["registration_pending"] and not any(snapshot["effective"].values())
    assert pending_tray.hotkey_manager.callbacks == {}
    assert not pending_tray.shortcut_controller.start_diagnostic()
    pending_tray.settings_snapshot()
    assert pending_tray._test_values == before
    pending_tray.hotkey_manager.acknowledge()
    snapshot = pending_tray.shortcut_controller.snapshot()
    assert not snapshot["registration_pending"] and snapshot["status"] == "ready"
    assert snapshot["effective"]["tray.screenshot"] == "Ctrl+Alt+S"
    assert pending_tray.shortcut_controller.start_diagnostic()
    pending_tray.hotkey_manager.hotkey_triggered.emit("Ctrl+Alt+S")
    assert pending_tray.shortcut_controller.snapshot()["diagnostic"] == {
        "state": "observed", "action_id": "tray.screenshot"}
    pending_tray.shortcut_controller.cancel_diagnostic()


def test_workspace_action_restores_without_requesting_capture(tray, qtbot, monkeypatch):
    window = _Selector()
    qtbot.addWidget(window)
    window.setWindowState(Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized)
    launch = Mock(return_value=window)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    tray._actions["tray.open_workspace"].trigger()
    assert not launch.call_args.kwargs.get("capture_requested", False)
    assert tray.selector_window is window
    assert window.isVisible() and not window.isMinimized()
    assert window.windowState() & Qt.WindowState.WindowMaximized
    assert tray.tray_menu.defaultAction() is tray._actions["tray.open_workspace"]


def test_workspace_open_preserves_managed_learning_workspace_without_capture(
    tray, qtbot, monkeypatch, tmp_path,
):
    window = _Selector()
    qtbot.addWidget(window)
    launch = Mock(return_value=window)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    workspace = tmp_path / "managed-learning"
    assert tray.show_selector_window(learning_workspace_root=workspace) is window
    assert launch.call_args.kwargs["learning_workspace_root"] == workspace
    assert not launch.call_args.kwargs.get("capture_requested", False)


@pytest.mark.parametrize("reason, opens", [
    (QSystemTrayIcon.ActivationReason.Trigger, True),
    (QSystemTrayIcon.ActivationReason.DoubleClick, True),
    (QSystemTrayIcon.ActivationReason.Context, False),
    (QSystemTrayIcon.ActivationReason.MiddleClick, False),
])
def test_icon_activation_does_not_route_context_click_to_capture(tray, monkeypatch, reason, opens):
    opener = Mock()
    monkeypatch.setattr(tray, "show_selector_window", opener)
    tray.tray_icon.activated.emit(reason)
    assert opener.call_count == int(opens)


def test_screenshot_entry_point_starts_a_screen_snip(tray, qtbot, monkeypatch):
    window = _Selector()
    qtbot.addWidget(window)
    launch = Mock(return_value=window)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    label = tray.tr("Снимок экрана: область, окно или экран") + "\tCtrl+Alt+S"
    assert tray._actions["tray.screenshot"].text() == label
    tray._actions["tray.screenshot"].setText("stale translation")
    tray.retranslate_ui()
    assert tray._actions["tray.screenshot"].text() == label
    tray._actions["tray.screenshot"].trigger()
    # Ctrl+Alt+S picks a region, a window or a screen; it no longer takes the
    # whole area configured on the Capture tab.
    assert launch.call_args.kwargs["snip_requested"] is True
    assert not launch.call_args.kwargs.get("capture_requested", False)
    assert tray.selector_window is window


def test_shortcut_snip_goes_through_the_window_router_and_the_tray_command_stays_local(
        tray, qtbot, monkeypatch):
    window = _Selector()
    qtbot.addWidget(window)
    launch = Mock(return_value=window)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    router = tray.snip_router
    # The shortcut asks the router; the tray command of this instance does not.
    assert tray.shortcut_controller._callbacks["tray.screenshot"] == tray.request_screen_snip
    assert router.endpoint.name.startswith("screph-peer-") and tray.snip_use_tracker is not None
    monkeypatch.setattr(router, "_peer_names", lambda _own: [])
    routes = []
    router.routed.connect(routes.append)
    tray.request_screen_snip()
    # No Screph window is open anywhere: this instance opens its own and snips.
    assert routes[0].kind == "open" and launch.call_args.kwargs["snip_requested"] is True
    assert tray.selector_window is window and tray.snip_use_tracker._window is window
    launch.reset_mock()
    requests = Mock()
    monkeypatch.setattr(router, "request", requests)
    tray._actions["tray.screenshot"].trigger()
    requests.assert_not_called()
    assert launch.call_args.kwargs["snip_requested"] is True
    tray._shutdown_admitted = True
    tray.request_screen_snip()
    requests.assert_not_called()
    tray._shutdown_admitted = False
    tray.cleanup()
    assert not router.endpoint._server.isListening()


def test_a_recording_takes_the_snip_at_once_while_no_working_window_is_open(tray, qtbot, monkeypatch):
    from screen_selector.capture.application import recording_snip

    window = _Selector()
    qtbot.addWidget(window)
    launch, snapshot, shown = Mock(return_value=window), Mock(return_value={"folder": "C:/one"}), Mock()
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    monkeypatch.setattr(tray, "show_notification", shown)
    recording = recording_snip.RunningRecording("Program", "HP", snapshot)
    monkeypatch.setattr(recording_snip, "find_recording", lambda _window: recording)
    tray.take_screen_snip()
    qtbot.waitUntil(lambda: shown.called, timeout=5000)
    # No window opens over the recorded work: the recording photographs its own window.
    snapshot.assert_called_once_with(None, age_ms=0, requested_by="hotkey")
    launch.assert_not_called()
    assert "Program · HP" in shown.call_args.args[1]
    # An open working window offers the choice of the area and of the place.
    tray.set_selector_window(window)
    window.show()
    tray.take_screen_snip()
    assert launch.call_args.kwargs["snip_requested"] is True and snapshot.call_count == 1


@pytest.mark.parametrize("tray", ["linux_x11"], indirect=True)
def test_x11_tray_keeps_explicit_screenshot_and_capability_gated_hotkeys(tray, qtbot, monkeypatch):
    window = _Selector()
    qtbot.addWidget(window)
    launch = Mock(return_value=window)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    expected = {value[0]: value[1] for value in tray.hotkey_manager.requests[-1][1].values()}
    assert tray.hotkey_manager.callbacks == expected
    assert tray._actions["tray.screenshot"].isEnabled()
    assert tray._actions["hotkeys"].isEnabled()
    assert tray.shortcut_controller.snapshot()["status"] == "ready"
    assert "Ctrl+Alt+R" in tray._actions["tray.record"].text()
    tray.retranslate_ui()
    tray._actions["tray.open_workspace"].trigger()
    assert not launch.call_args.kwargs.get("capture_requested", False)
    assert not launch.call_args.kwargs.get("snip_requested", False)
    tray._actions["tray.screenshot"].trigger()
    assert launch.call_args.kwargs["snip_requested"] is True


@pytest.mark.parametrize("state, can_stop", [
    (RecordingState.IDLE, False),
    (RecordingState.STARTING, True),
    (RecordingState.RECORDING, True),
    (RecordingState.PAUSED, True),
    (RecordingState.STOPPING, False),
    (RecordingState.UNAVAILABLE, False),
])
def test_recording_menu_reads_owner_state(tray, qtbot, state, can_stop):
    window = _Selector()
    qtbot.addWidget(window)
    tray.set_selector_window(window)
    # Simulate a change made outside the tray. No tray toggle is called.
    window.state = state
    tray.tray_menu.aboutToShow.emit()
    assert tray._actions["tray.stop"].isEnabled() is can_stop
    assert tray._actions["recording_status"].text() in tray.tray_icon.setToolTip.call_args.args[0]
    window.toggle_capture_recording.assert_not_called()


def test_stop_menu_is_not_a_pause_toggle(tray, qtbot):
    window = _Selector(RecordingState.PAUSED)
    qtbot.addWidget(window)
    tray.set_selector_window(window)
    tray._actions["tray.stop"].trigger()
    window.stop_capture_recording.assert_called_once_with()
    window.toggle_capture_recording.assert_not_called()
    assert window.state is RecordingState.IDLE
    assert not tray._actions["tray.stop"].isEnabled()


def test_failed_stop_does_not_publish_a_stopped_state(tray, qtbot):
    window = _Selector(RecordingState.RECORDING)
    qtbot.addWidget(window)
    window.stop_capture_recording.side_effect = None
    window.stop_capture_recording.return_value = RecordingControlResult(
        False, "failed", RecordingState.RECORDING, "device-busy"
    )
    tray.set_selector_window(window)
    tray._actions["tray.stop"].trigger()
    assert window.state is RecordingState.RECORDING
    assert tray._actions["tray.stop"].isEnabled()
    assert "device-busy" in tray.tray_icon.showMessage.call_args.args[1]


def test_stop_without_workspace_does_not_create_one(tray, monkeypatch):
    launch = Mock()
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    tray.stop_recording()
    launch.assert_not_called()


def test_hidden_voice_window_is_reused(tray, qtbot, monkeypatch):
    from voice_control.ui import speech_recognition_gui
    window = QWidget()
    qtbot.addWidget(window)
    create = Mock(return_value=window)
    monkeypatch.setattr(speech_recognition_gui, "main", create)
    for _ in range(3):
        tray.run_voice_interface()
        assert window.isVisible()
        window.close()
        assert isValid(window) and not window.isVisible()
    create.assert_called_once()
    assert tray.voice_recognition_window is window


def test_destroying_old_window_does_not_detach_new_selector(tray, owned_widgets):
    old, current = owned_widgets(_Selector()), owned_widgets(_Selector())
    tray.set_selector_window(old)
    tray.set_selector_window(current)
    old.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert tray.selector_window is current
    current.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert tray.selector_window is None
    assert tray._recording_state() == "closed"
    assert tray._recording_status_timer.isActive()  # also polls shell/preferences
    assert not tray._actions["tray.stop"].isEnabled()


def test_retired_selector_is_not_reported_as_recording(tray, qtbot):
    window = _Selector(RecordingState.RECORDING)
    qtbot.addWidget(window)
    tray.set_selector_window(window)
    window._selector_close_accepted = True
    tray.refresh_recording_state()
    assert tray.selector_window is None
    assert tray._recording_state() == "closed"


def test_cleanup_stops_status_updates_and_ignores_late_click(tray, qtbot, monkeypatch):
    window = _Selector()
    qtbot.addWidget(window)
    tray.set_selector_window(window)
    tray.cleanup()
    tray.cleanup()
    launch = Mock()
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    tray.tray_icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert not tray._recording_status_timer.isActive()
    launch.assert_not_called()
    tray.hotkey_manager.stop.assert_called_once_with()


def test_live_menu_preview_has_same_commands_and_cannot_execute_them(tray, qtbot, monkeypatch):
    dispatch = Mock()
    monkeypatch.setattr(tray, "_dispatch", dispatch)
    tray._rebuild_menu()
    preview = tray.build_menu_preview()
    qtbot.addWidget(preview)

    def leaves(menu):
        for action in menu.actions():
            if action.menu() is not None:
                yield from leaves(action.menu())
            elif not action.isSeparator():
                yield action

    actual = [(item.objectName(), item.text(), item.isEnabled()) for item in leaves(tray.tray_menu)]
    shown = [(item.objectName(), item.text(), item.isEnabled()) for item in leaves(preview)]
    assert actual == shown
    for item in leaves(preview):
        item.trigger()
    dispatch.assert_not_called()


def test_hide_preserves_live_recording_and_reopen_requests_no_screenshot(tray, qtbot, monkeypatch):
    management, selector, voice = QWidget(), _Selector(RecordingState.RECORDING), QWidget()
    for window in (management, selector, voice):
        qtbot.addWidget(window)
        window.show()
    tray.set_management_window(management)
    tray.set_selector_window(selector)
    tray.voice_recognition_window = voice
    assert tray.hide_windows()
    assert all(not window.isVisible() and isValid(window) for window in (management, selector, voice))
    assert selector.state is RecordingState.RECORDING
    assert not getattr(selector, "_selector_close_accepted", False)
    selector.toggle_capture_recording.assert_not_called()
    selector.stop_capture_recording.assert_not_called()
    launch = Mock(return_value=selector)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    tray._actions["tray.open_workspace"].trigger()
    assert selector.isVisible()
    assert not launch.call_args.kwargs.get("capture_requested", False)
    selector.stop_capture_recording.assert_not_called()


def test_hide_is_unavailable_without_tray_transport(tray, qtbot, monkeypatch):
    selector = _Selector()
    qtbot.addWidget(selector)
    selector.show()
    tray.set_selector_window(selector)
    monkeypatch.setattr(_TrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    assert not tray.hide_windows()
    assert selector.isVisible()
    selector.stop_capture_recording.assert_not_called()


@pytest.mark.parametrize("surface,management_shown,workspace_shown", [
    ("both", True, True), ("workspace", False, True),
    ("settings", True, False), ("tray", False, False),
])
def test_initial_surface_uses_one_read_only_policy(tray, qtbot, monkeypatch, surface,
                                                  management_shown, workspace_shown):
    management, selector = QWidget(), _Selector()
    qtbot.addWidget(management)
    qtbot.addWidget(selector)
    tray.set_management_window(management)
    launch = Mock(return_value=selector)
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    scheduled = []
    monkeypatch.setattr(QTimer, "singleShot", lambda delay, callback: scheduled.append(callback))
    before = dict(tray._test_values)
    tray.configure_startup(surface)
    for callback in scheduled:
        callback()
    assert management.isVisible() is management_shown
    assert selector.isVisible() is workspace_shown
    assert launch.call_count == int(workspace_shown)
    if workspace_shown:
        assert not launch.call_args.kwargs.get("capture_requested", False)
    assert tray._test_values == before
    selector.toggle_capture_recording.assert_not_called()


def test_tray_only_startup_falls_back_to_management_when_shell_is_missing(tray, qtbot, monkeypatch):
    management = QWidget()
    qtbot.addWidget(management)
    tray.set_management_window(management)
    monkeypatch.setattr(_TrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    monkeypatch.setattr(QTimer, "singleShot", lambda delay, callback: None)
    launch = Mock()
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    tray.configure_startup("tray")
    assert management.isVisible()
    launch.assert_not_called()


def test_deferred_startup_callbacks_are_inert_after_cleanup(tray, monkeypatch):
    scheduled = []
    monkeypatch.setattr(QTimer, "singleShot", lambda delay, callback: scheduled.append(callback))
    launch = Mock()
    monkeypatch.setattr(tray_module, "launch_main_window", launch)
    tray.configure_startup("workspace")
    assert len(scheduled) == 2
    tray.cleanup()
    for callback in scheduled:
        callback()
    launch.assert_not_called()
    tray.tray_icon.showMessage.assert_not_called()


def test_late_destroy_signal_does_not_clear_new_global_window(qtbot, monkeypatch):
    old, current = QWidget(), QWidget()
    qtbot.addWidget(old)
    qtbot.addWidget(current)
    monkeypatch.setattr(selector_module, "_main_window_instance", current)
    selector_module._clear_main_window_instance(old)
    assert selector_module.get_main_window_instance() is current
    current._selector_close_accepted = True
    assert selector_module.get_main_window_instance() is None


@pytest.mark.parametrize("retire", [False, True])
def test_delayed_startup_work_is_scoped_to_window(qtbot, retire):
    window = QWidget()
    qtbot.addWidget(window)
    callback = Mock()
    selector_module._schedule_window_callback(window, 0, callback)
    window._selector_close_accepted = retire
    qtbot.wait(20)
    assert callback.call_count == (0 if retire else 1)


def test_deleted_window_cancels_delayed_startup_work(qtbot, owned_widgets):
    window = owned_widgets(QWidget())
    callback = Mock()
    selector_module._schedule_window_callback(window, 30, callback)
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qtbot.wait(50)
    callback.assert_not_called()


def _close_surface():
    data = SimpleNamespace(save_auto_save_now=Mock(return_value=(True, "autosave")), stop_auto_save=Mock())
    capture = SimpleNamespace(auto_save_recording_before_close=Mock(return_value=(True, "capture")), cleanup=Mock())
    return SimpleNamespace(
        unsaved_changes=True,
        canvas_controller=SimpleNamespace(data_manager=data),
        screen_capture_widget=capture,
        ui_manager=SimpleNamespace(cleanup_resources=Mock()),
        disconnect_voice_annotation_signals=Mock(),
    )


def test_accepted_close_retires_once_even_when_one_cleanup_fails(monkeypatch):
    window = _close_surface()
    data = window.canvas_controller.data_manager
    data.stop_auto_save.side_effect = RuntimeError("stop failed")
    window.ui_manager.cleanup_resources.side_effect = RuntimeError("UI cleanup failed")
    save_state = Mock()
    monkeypatch.setattr(window_events, "save_window_state", save_state)
    for _ in range(2):
        event = QCloseEvent()
        window_events.handle_close_event(window, event)
        assert event.isAccepted()
    assert window._selector_close_accepted
    data.save_auto_save_now.assert_called_once_with(skip_unchanged=True)
    window.screen_capture_widget.cleanup.assert_called_once_with()
    save_state.assert_called_once_with(window)


def test_rejected_autosave_close_keeps_live_selector(monkeypatch):
    window = _close_surface()
    window.canvas_controller.data_manager.save_auto_save_now.return_value = (False, "unwritable")
    monkeypatch.setattr(window_events, "_confirm_close_despite_failed_autosave", lambda *_, **__: False)
    event = QCloseEvent()
    window_events.handle_close_event(window, event)
    assert not event.isAccepted()
    assert not getattr(window, "_selector_close_accepted", False)
    window.ui_manager.cleanup_resources.assert_not_called()
    window.screen_capture_widget.cleanup.assert_not_called()


def test_launcher_recreates_accepted_closed_window_without_late_global_clear(qapp, monkeypatch, tmp_path, owned_widgets):
    import gui.theme

    autosave = str(tmp_path / "autosave")

    class Window(_Selector):
        def __init__(self, *, auto_save_base_dir, **_):
            super().__init__()
            assert auto_save_base_dir == autosave
            surface = _close_surface()
            for name, value in vars(surface).items():
                setattr(self, name, value)
            owned_widgets(self)

        def closeEvent(self, event):
            window_events.handle_close_event(self, event)

    monkeypatch.setattr(selector_module, "_main_window_instance", None)
    monkeypatch.setattr(selector_module, "MainWindow", Window)
    monkeypatch.setattr(selector_module, "install_global_spinbox_scrubbing", lambda _: None)
    monkeypatch.setattr(selector_module, "finalize_window_state_after_show", lambda _: None)
    monkeypatch.setattr(selector_module, "_load_autosave_or_start_new_project", Mock())
    monkeypatch.setattr(selector_module, "_frame_service", Mock())
    monkeypatch.setattr(gui.theme, "apply_global_theme", lambda *_, **__: None)
    monkeypatch.setattr(window_events, "save_window_state", lambda _: None)
    settings = SimpleNamespace(get_setting=lambda key, default=None, **_: {"ui.auto_save_path": autosave}.get(key, default))
    kwargs = dict(settings_manager=settings, q_application_instance=qapp, voice_session_runtime=object())
    old = selector_module.launch_main_window(**kwargs)
    assert old is not None and old.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    assert old.close()
    current = selector_module.launch_main_window(**kwargs)
    assert current is not None and current is not old
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(old)
    assert selector_module.get_main_window_instance() is current


@pytest.mark.parametrize("registry_first", [False, True])
def test_undo_registry_callbacks_respect_native_teardown(owned_widgets, registry_first):
    from screen_selector.selector.application.undo.history_contracts import HistoryKey
    from screen_selector.selector.application.undo.undo_context_registry import UndoContextRegistry

    class Adapter(QObject):
        history_changed = Signal()

        def __init__(self):
            super().__init__()
            self.key = HistoryKey("test", "teardown", 0)

    root = owned_widgets(QWidget())
    adapter = Adapter()
    registry = UndoContextRegistry()
    changes = []
    try:
        registry.register(adapter, root_widget=root, project_fallback=True)
        registry.active_history_changed.connect(lambda: changes.append("changed"))
        adapter.history_changed.emit()
        assert changes == ["changed"]  # normal history delivery is preserved
        changes.clear()
        if registry_first:
            registry.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert not isValid(registry)
            adapter.history_changed.emit()
            root.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert changes == []  # neither callback enters a deleted QObject
        else:
            root.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert registry.keys() == ()
            changes.clear()
            adapter.history_changed.emit()
            assert changes == []  # unregister disconnected the live adapter
    finally:
        for owner in (registry, adapter):
            if isValid(owner):
                owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
