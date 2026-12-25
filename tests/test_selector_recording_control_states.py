"""Public owner transitions, without a native recording or device worker."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from screen_selector.capture import controller as capture_module
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.selector.application.recording_control import RecordingState
from screen_selector.selector.main_window import MainWindow


class _RecordingOwner:
    def __init__(self):
        self.recording_state = "stopped"
        self.calls = []
        self.reject_stop = False

    @property
    def is_recording(self):
        return self.recording_state == "recording"

    @property
    def is_paused(self):
        return self.recording_state == "paused"

    def start_recording(self, **kwargs):
        self.calls.append("start")
        self.recording_state = "starting"
        return True

    def stop_recording(self):
        self.calls.append("stop")
        if not self.reject_stop:
            self.recording_state = "stopped" if self.recording_state == "starting" else "stopping"
        return True

    def pause_recording(self):
        self.calls.append("pause")
        self.recording_state = "paused"
        return True

    def resume_recording(self):
        self.calls.append("resume")
        self.recording_state = "recording"
        return True


class _ControllerProbe:
    LIVE_SOURCE_TYPES = ScreenCaptureController.LIVE_SOURCE_TYPES
    recording_state = ScreenCaptureController.recording_state
    start_recording = ScreenCaptureController.start_recording
    stop_recording = ScreenCaptureController.stop_recording
    pause_recording = ScreenCaptureController.pause_recording
    resume_recording = ScreenCaptureController.resume_recording
    _is_screen_source = ScreenCaptureController._is_screen_source
    _is_live_source = ScreenCaptureController._is_live_source
    _current_source_type = ScreenCaptureController._current_source_type
    _is_action_sequence_strategy = ScreenCaptureController._is_action_sequence_strategy
    _confirm_external_recording_replacement = ScreenCaptureController._confirm_external_recording_replacement
    tr = staticmethod(lambda text: text)

    def __init__(self, source="screen", strategy="simple"):
        self.recording_controller = _RecordingOwner()
        self.action_sequence_controller = _RecordingOwner()
        self.source_controller = _RecordingOwner()
        self._cleanup_started = False
        self.pending_import = False
        self.external = False
        self._recording_replace_dialog = None
        self.parent_widget = None
        self.model = SimpleNamespace(
            capture_settings=SimpleNamespace(source_settings=SimpleNamespace(source_type=source),
                                             recording_strategy=strategy),
            frame_manager=SimpleNamespace(has_external_source=lambda: self.external,
                                          timeline_id="test", timeline_revision=1,
                                          get_frame_count=lambda: 2),
        )

    def has_pending_media_import(self):
        return self.pending_import


class _CaptureProbe:
    recording_state = ScreenCaptureWidget.recording_state
    start_recording = ScreenCaptureWidget.start_recording
    stop_recording = ScreenCaptureWidget.stop_recording
    pause_recording = ScreenCaptureWidget.pause_recording
    resume_recording = ScreenCaptureWidget.resume_recording

    def __init__(self, controller):
        self.controller = controller


class _WindowProbe:
    recording_state = MainWindow.recording_state
    toggle_capture_recording = MainWindow.toggle_capture_recording
    stop_capture_recording = MainWindow.stop_capture_recording

    def __init__(self, controller):
        self.screen_capture_widget = _CaptureProbe(controller)


@pytest.fixture(autouse=True)
def supported_platform(monkeypatch):
    monkeypatch.setattr(capture_module, "supports_screen_capture", lambda: True)
    monkeypatch.setattr(capture_module, "supports_live_source_capture", lambda: True)
    monkeypatch.setattr(capture_module, "supports_action_recording", lambda: True)


@pytest.mark.parametrize("source,owner_name", [
    ("screen", "recording_controller"), ("camera", "source_controller"),
    ("stream", "source_controller"),
])
def test_async_start_and_stop_keep_actual_owner_state(source, owner_name):
    controller = _ControllerProbe(source)
    window = _WindowProbe(controller)
    owner = getattr(controller, owner_name)
    started = window.toggle_capture_recording()
    assert (started.ok, started.status, started.state) == (True, "starting", RecordingState.STARTING)
    assert window.toggle_capture_recording().status == "unchanged"
    assert owner.calls == ["start"]
    # First accepted frame changes the real owner later, without a tray state cache.
    owner.recording_state = "recording"
    assert window.recording_state() is RecordingState.RECORDING
    stopped = window.stop_capture_recording()
    assert (stopped.ok, stopped.status, stopped.state) == (True, "stopping", RecordingState.STOPPING)
    assert window.toggle_capture_recording().status == "unchanged"
    assert window.stop_capture_recording().status == "unchanged"
    assert owner.calls == ["start", "stop"]
    # Storage publication owns completion; accepted Stop cannot claim idle early.
    owner.recording_state = "stopped"
    assert window.recording_state() is RecordingState.IDLE


@pytest.mark.parametrize("source,owner_name,strategy", [
    ("screen", "recording_controller", "simple"),
    ("screen", "action_sequence_controller", "action_sequence"),
    ("camera", "source_controller", "simple"),
])
def test_stop_cancels_actual_starting_owner(source, owner_name, strategy):
    controller = _ControllerProbe(source, strategy)
    window = _WindowProbe(controller)
    assert window.toggle_capture_recording().state is RecordingState.STARTING
    stopped = window.stop_capture_recording()
    assert (stopped.ok, stopped.status, stopped.state) == (True, "stopped", RecordingState.IDLE)
    assert getattr(controller, owner_name).calls == ["start", "stop"]


@pytest.mark.parametrize("source", ["media_files", "video_file", "image_sequence", "unknown"])
def test_static_and_unknown_sources_do_not_fall_back_to_screen_recording(source):
    controller = _ControllerProbe(source)
    window = _WindowProbe(controller)
    assert window.recording_state() is RecordingState.UNAVAILABLE
    assert not window.toggle_capture_recording().ok
    assert not controller.start_recording()
    assert all(not owner.calls for owner in (controller.recording_controller,
                                            controller.action_sequence_controller,
                                            controller.source_controller))


@pytest.mark.parametrize("source,policy,strategy", [
    ("screen", "supports_screen_capture", "simple"),
    ("screen", "supports_action_recording", "action_sequence"),
    ("camera", "supports_live_source_capture", "simple"),
    ("stream", "supports_live_source_capture", "simple"),
])
def test_unavailable_platform_gates_start_without_worker(source, policy, strategy, monkeypatch):
    monkeypatch.setattr(capture_module, policy, lambda: False)
    controller = _ControllerProbe(source, strategy)
    assert controller.recording_state() == "unavailable"
    assert not controller.start_recording()


@pytest.mark.parametrize("field", ["pending_import", "_cleanup_started"])
def test_capture_busy_or_retired_owner_is_unavailable(field):
    controller = _ControllerProbe()
    setattr(controller, field, True)
    assert _WindowProbe(controller).recording_state() is RecordingState.UNAVAILABLE
    assert not controller.start_recording()


def test_active_owner_remains_stoppable_after_source_selection_changes():
    controller = _ControllerProbe("media_files")
    controller.source_controller.recording_state = "starting"
    window = _WindowProbe(controller)
    assert window.recording_state() is RecordingState.STARTING
    stopped = window.stop_capture_recording()
    assert stopped.ok and stopped.state is RecordingState.UNAVAILABLE
    assert controller.source_controller.calls == ["stop"]


def test_stop_rejection_cannot_be_reported_as_success():
    controller = _ControllerProbe()
    controller.recording_controller.recording_state = "recording"
    controller.recording_controller.reject_stop = True
    result = _WindowProbe(controller).stop_capture_recording()
    assert not result.ok and result.state is RecordingState.RECORDING
    assert "stop_rejected" in result.error


def test_pending_timeline_replacement_is_starting_and_stop_revokes_confirmation(qtbot, monkeypatch):
    from ui_common import non_blocking_dialogs

    callbacks = []

    def show_dialog(dialog, **kwargs):
        qtbot.addWidget(dialog)
        callbacks.append(kwargs["on_finished"])

    monkeypatch.setattr(non_blocking_dialogs, "show_non_blocking_dialog", show_dialog)
    controller = _ControllerProbe()
    controller.external = True
    window = _WindowProbe(controller)
    started = window.toggle_capture_recording()
    assert started.ok and started.state is RecordingState.STARTING
    assert isinstance(controller._recording_replace_dialog, QMessageBox)
    assert window.toggle_capture_recording().status == "unchanged"
    assert len(callbacks) == 1
    assert window.stop_capture_recording().state is RecordingState.IDLE
    assert controller._recording_replace_dialog is None
    # A late acceptance from the revoked dialog cannot create a recording.
    callbacks[0](QMessageBox.StandardButton.Yes)
    assert controller.recording_controller.calls == []


def test_unknown_or_failed_capture_snapshot_is_unavailable():
    for snapshot in (lambda: "unexpected", lambda: (_ for _ in ()).throw(RuntimeError("retired"))):
        window = _WindowProbe(_ControllerProbe())
        window.screen_capture_widget = SimpleNamespace(recording_state=snapshot)
        assert window.recording_state() is RecordingState.UNAVAILABLE
