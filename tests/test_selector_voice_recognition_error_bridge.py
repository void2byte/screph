from types import SimpleNamespace
import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from screen_selector.selector.integrations.voice.voice_annotation_adapter import (
    VoiceAnnotationHandler,
    _log_voice_terminal_failure,
)
from screen_selector.selector.integrations.voice.voice_annotation_binder import (
    VoiceAnnotationBinder,
)
from screen_selector.selector.main_window import MainWindow
from screen_selector.voice_annotation_settings import (
    VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
)
from voice_control.session import VoiceFailure, VoiceFailureCode


class _Runtime:
    @staticmethod
    def is_enabled():
        return True


def test_expected_provider_unavailability_is_logged_as_warning(caplog):
    failure = VoiceFailure(
        VoiceFailureCode.PROVIDER_UNAVAILABLE,
        "configured Vosk model directory is missing",
        retryable=True,
    )

    with caplog.at_level(logging.WARNING):
        _log_voice_terminal_failure(failure, failure.message)

    record = caplog.records[-1]
    assert record.levelno == logging.WARNING
    assert "VA-SEL-037" in record.message


class _Settings:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.saved = []

    def get_setting(self, key, default=None, expected_type=None):
        if key == VOICE_ANNOTATION_AUTOSTART_SETTING_KEY:
            return self.enabled
        return default

    def set_setting(self, key, value):
        self.saved.append((key, value))
        self.enabled = bool(value)
        return True


class _InterceptableWidget(QObject):
    recognition_error = Signal(str)
    voice_session_started = Signal(object)
    voice_session_terminal = Signal(object)
    annotation_finalize_requested = Signal()
    annotation_cancelled = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.internal_dialog_calls = []
        self.recognition_error.connect(self._show_runtime_recognition_error_dialog)

    def _show_runtime_recognition_error_dialog(self, message):
        self.internal_dialog_calls.append(message)


def test_selector_adapter_replaces_widget_recognition_error_dialog(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.selector.integrations.voice.voice_annotation_adapter.FullVoiceAnnotationWidget",
        _InterceptableWidget,
    )
    handler = VoiceAnnotationHandler(
        None,
        _Settings(),
        voice_session_runtime=_Runtime(),
    )
    received = []
    handler.recognition_error.connect(received.append)

    widget = handler._ensure_widget()
    widget.recognition_error.emit("speech failed")
    widget.recognition_error.emit("duplicate terminal failure")

    assert widget.internal_dialog_calls == []
    assert received == ["speech failed"]


def test_selector_adapter_opens_speech_recognition_settings():
    opened_window = object()
    handler = VoiceAnnotationHandler(
        None,
        _Settings(),
        voice_session_runtime=_Runtime(),
    )
    handler.widget = SimpleNamespace(
        open_settings_dialog=lambda: opened_window,
    )

    assert handler.open_recognition_settings() is opened_window


class _SignalOwner(QObject):
    error_occurred = Signal(str, str)
    recognition_error = Signal(str)
    annotation_updated = Signal(str, str)


def test_voice_binder_routes_recognition_error_to_canvas_handler():
    handler = _SignalOwner()
    received = []
    window = SimpleNamespace(
        voice_annotation_handler=handler,
        _on_voice_annotation_error=lambda *_args: None,
        _on_voice_recognition_error=received.append,
        _on_annotation_updated_log=lambda *_args: None,
    )
    binder = VoiceAnnotationBinder(window)
    binder.connect()

    handler.recognition_error.emit("speech failed")

    assert received == ["speech failed"]
    binder.disconnect()


def test_canvas_recognition_error_dialog_can_disable_only_autostart(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    window.canvas_view = QWidget(window)
    window.settings_manager = _Settings()
    statuses = []
    window.update_status_bar = statuses.append

    MainWindow._on_voice_recognition_error(window, "speech failed")
    (dialog,) = window._non_blocking_dialogs
    assert dialog.parentWidget() is window.canvas_view
    assert not dialog.isModal() and window.settings_manager.saved == []
    dialog.checkBox().setChecked(True)
    dialog.close()

    assert window.settings_manager.saved == [
        (VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, False)
    ]
    assert "ручной запуск доступен" in statuses[-1]


def test_voice_error_opens_recognition_settings_without_suspending_canvas(qtbot):
    events = []
    window = QWidget()
    qtbot.addWidget(window)
    window.canvas_view = QWidget(window)
    window.settings_manager = _Settings()
    window.voice_annotation_handler = SimpleNamespace(
        open_recognition_settings=lambda: events.append("recognition_settings")
    )
    window.ui_manager = SimpleNamespace(
        suspend_magnifier_for_modal=lambda: events.append("suspend"),
        resume_magnifier_after_modal=lambda: events.append("resume"),
    )
    window.update_status_bar = lambda _message: None
    window.show_selector_settings_dialog = lambda: events.append("canvas_settings")

    MainWindow._on_voice_recognition_error(window, "speech failed")
    (dialog,) = window._non_blocking_dialogs
    assert events == [] and not dialog.isModal()
    (button,) = [
        b
        for b in dialog.buttons()
        if dialog.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole
    ]
    button.click()
    assert events == ["recognition_settings"]
    assert not window._non_blocking_dialogs


def test_canvas_voice_request_honors_autostart_setting(monkeypatch):
    callbacks = []
    monkeypatch.setattr(
        "screen_selector.selector.main_window.QTimer.singleShot",
        lambda _delay, callback: callbacks.append(callback),
    )
    window = SimpleNamespace(
        settings_manager=_Settings(enabled=False),
        ui_manager=SimpleNamespace(start_voice_annotation=lambda **_kwargs: None),
    )

    MainWindow.on_voice_annotation_requested_on_canvas(window, "element-1")

    assert callbacks == []
