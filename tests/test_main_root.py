"""Root-level smoke tests for legacy capture entry points."""

from types import SimpleNamespace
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
    timeline_track_item_clicked = Signal(str, object)
    timeline_selection_changed = Signal()
    media_import_state_changed = Signal(object)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, parent, translation_manager, *, settings_manager=None):
        super().__init__(parent)
        del translation_manager, settings_manager
        self.compact_mode = None
        # The widget binds clip groups through the controller's view.
        self.view = SimpleNamespace(bind_clip_groups=lambda _controller: None)

    def setup_ui(self, layout) -> None:
        layout.addWidget(QLabel("main-root smoke"))

    def retranslate_ui(self) -> None:
        return None

    def set_compact_mode(self, enabled: bool = True) -> None:
        self.compact_mode = bool(enabled)

    def start_recording(self) -> bool:
        return True

    def stop_recording(self) -> bool:
        return True

    def pause_recording(self) -> bool:
        return True

    def resume_recording(self) -> bool:
        return True

    def is_recording(self) -> bool:
        return False

    def get_frame_count(self) -> int:
        return 0

    def cleanup(self) -> None:
        return None


def test_main_root_capture_widget_smoke(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.capture.widget.ScreenCaptureController",
        _DummyController,
    )
    # Plugin contributions need the real Capture view; this is a widget smoke test.
    monkeypatch.setattr("screen_selector.capture.plugin_host.install_capture_plugins", lambda owner: None)

    widget = ScreenCaptureWidget(_DummyTranslationManager())
    try:
        assert widget.compact_mode is True
        assert widget.controller.compact_mode is True
        assert widget.is_recording() is False
        assert widget.get_frame_count() == 0
    finally:
        widget.deleteLater()
        _APP.processEvents()
