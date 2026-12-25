from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from screen_selector.selector.application.recording_control import (
    RecordingControlResult,
    RecordingState,
)
from screen_selector.selector.main_window import MainWindow
from screen_selector.tray.app import ScreenSelectorTrayApp


class _Capture:
    def __init__(self):
        self.recording = False
        self.paused = False
        self.calls = []
        self.reject_start = False

    def is_recording(self):
        return self.recording

    def is_paused(self):
        return self.paused

    def recording_state(self):
        if self.paused:
            return "paused"
        return "recording" if self.recording else "idle"

    def start_recording(self):
        self.calls.append("start")
        if self.reject_start:
            return False
        self.recording = True
        return True

    def pause_recording(self):
        self.calls.append("pause")
        self.recording = False
        self.paused = True
        return True

    def resume_recording(self):
        self.calls.append("resume")
        self.paused = False
        self.recording = True
        return True

    def stop_recording(self):
        self.calls.append("stop")
        self.paused = False
        self.recording = False
        return True


class _WindowProbe:
    recording_state = MainWindow.recording_state
    toggle_capture_recording = MainWindow.toggle_capture_recording
    stop_capture_recording = MainWindow.stop_capture_recording

    def __init__(self, capture):
        self.screen_capture_widget = capture


class _ShutdownWindowProbe:
    has_unsaved_project_changes = MainWindow.has_unsaved_project_changes
    save_project_for_update = MainWindow.save_project_for_update
    close_for_update = MainWindow.close_for_update

    def __init__(self):
        self.unsaved_changes = True
        self.new_frames = False
        self.project_state = SimpleNamespace(has_unwritten_frames=lambda: self.new_frames)
        self._closing_for_update = False
        self.save_calls = 0
        self.close_calls = 0

    def handle_save_project(self):
        self.save_calls += 1
        self.unsaved_changes = False

    @staticmethod
    def isVisible():
        return True

    def close(self):
        self.close_calls += 1
        return True


def test_selector_recording_control_cycles_public_capture_operations():
    capture = _Capture()
    window = _WindowProbe(capture)

    started = window.toggle_capture_recording()
    paused = window.toggle_capture_recording()
    resumed = window.toggle_capture_recording()

    assert (started.ok, started.status, started.state) == (
        True,
        "started",
        RecordingState.RECORDING,
    )
    assert (paused.ok, paused.status, paused.state) == (
        True,
        "paused",
        RecordingState.PAUSED,
    )
    assert (resumed.ok, resumed.status, resumed.state) == (
        True,
        "resumed",
        RecordingState.RECORDING,
    )
    assert capture.calls == ["start", "pause", "resume"]

    stopped = window.stop_capture_recording()
    assert (stopped.ok, stopped.status, stopped.state) == (
        True,
        "stopped",
        RecordingState.IDLE,
    )
    assert capture.calls == ["start", "pause", "resume", "stop"]


def test_selector_recording_control_reports_rejected_transition():
    capture = _Capture()
    capture.reject_start = True
    result = _WindowProbe(capture).toggle_capture_recording()

    assert result.ok is False
    assert result.status == "failed"
    assert result.state is RecordingState.IDLE
    assert "transition_rejected" in result.error


def test_tray_recording_notification_waits_for_actual_owner_event():
    class Selector:
        def toggle_capture_recording(self):
            return RecordingControlResult(
                True,
                "paused",
                RecordingState.PAUSED,
            )

    class TrayProbe:
        selector_window = Selector()
        _recording_command = ScreenSelectorTrayApp._recording_command
        _recording_state = staticmethod(lambda: "recording")

        def __init__(self):
            self._cleanup_started = False
            self._shutdown_admitted = False
            self.refreshes = 0
            self.notifications = []

        def refresh_recording_state(self):
            self.refreshes += 1

        @staticmethod
        def tr(text):
            return text

        def show_notification(self, *payload, **options):
            self.notifications.append((payload, options))

    tray = TrayProbe()

    ScreenSelectorTrayApp.toggle_recording(tray)

    assert tray.refreshes == 1
    assert tray.notifications == []  # Accepted command is not a completed event.
    ScreenSelectorTrayApp._recording_event(tray, "Запись приостановлена")
    assert tray.refreshes == 2
    assert tray.notifications == [(("Запись", "Запись приостановлена"),
                                  {"category": "recording", "route": "tray.open_workspace"})]


def test_selector_shutdown_contract_encapsulates_project_and_close_state():
    window = _ShutdownWindowProbe()

    assert window.has_unsaved_project_changes() is True
    assert window.save_project_for_update() is True
    assert window.has_unsaved_project_changes() is False
    window.new_frames = True  # Recorded frames are in no mark of the project.
    assert window.has_unsaved_project_changes() is True
    assert window.close_for_update() is True
    assert window._closing_for_update is True
    assert window.save_calls == 1
    assert window.close_calls == 1


def test_tray_recording_flow_does_not_reach_capture_widget_internals():
    source = Path("screen_selector/tray/app.py").read_text(encoding="utf-8")
    app_source = Path("gui/app.py").read_text(encoding="utf-8")

    assert "capture_widget._toggle_recording" not in source
    assert "._toggle_recording()" not in source
    assert "selector_window.screen_capture_widget" not in source
    assert "toggle_capture_recording" in source
    assert "screen_capture_widget" not in app_source
    assert "recording_state" in app_source
    assert "stop_capture_recording" in app_source
    assert "selector_window._closing_for_update" not in app_source
    assert 'getattr(selector_window, "unsaved_changes"' not in app_source
    assert "save_project_for_update" in app_source
    assert "close_for_update" in app_source
