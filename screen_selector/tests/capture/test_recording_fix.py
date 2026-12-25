from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.capture.widget import ScreenCaptureWidget


_APP = QApplication.instance() or QApplication([])


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


class _DummyController(QObject):
    frame_captured = Signal(object)
    frame_selected = Signal(int)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)
    timeline_track_item_clicked = Signal(str, object)

    def __init__(self, parent, translation_manager, *, settings_manager=None):
        super().__init__(parent)
        del translation_manager, settings_manager
        self.recording = False
        self.paused = False

    def setup_ui(self, layout) -> None:
        layout.addWidget(QLabel("recording smoke"))

    def retranslate_ui(self) -> None:
        return None

    def set_compact_mode(self, enabled: bool = True) -> None:
        del enabled

    def start_recording(self) -> bool:
        self.recording = True
        self.paused = False
        return True

    def pause_recording(self) -> bool:
        self.paused = True
        return True

    def resume_recording(self) -> bool:
        self.paused = False
        return True

    def stop_recording(self) -> bool:
        self.recording = False
        self.paused = False
        return True

    def is_recording(self) -> bool:
        return self.recording

    def get_frame_count(self) -> int:
        return 0

    def refresh_timeline_implementation(self) -> None:
        return None

    def cleanup(self) -> None:
        return None


def test_recording_api_uses_callable_state_methods(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.capture.widget.ScreenCaptureController",
        _DummyController,
    )
    widget = ScreenCaptureWidget(_DummyTranslationManager())
    try:
        assert callable(widget.is_recording)
        assert widget.is_recording() is False

        assert widget.start_recording() is True
        assert widget.is_recording() is True

        assert widget.pause_recording() is True
        assert widget.controller.paused is True

        assert widget.resume_recording() is True
        assert widget.controller.paused is False

        assert widget.stop_recording() is True
        assert widget.is_recording() is False
        assert widget.get_frame_count() == 0
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()
