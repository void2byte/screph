from types import SimpleNamespace

from PySide6.QtCore import QPoint, Signal
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from screen_selector.selector.integrations.voice import (
    voice_annotation_adapter as adapter_mod,
)
from screen_selector.selector.integrations.voice.voice_annotation_adapter import (
    VoiceAnnotationHandler,
    VoiceAnnotationSessionKind,
)
from voice_control.session import VoiceSessionState
from tests.selector_voice_support import install_voice_project
from screen_selector.selector.integrations.voice.target_authority import VoiceRequest
from voice_control.utils.widget_positioning import WidgetPositioningHelper


_APP = QApplication.instance() or QApplication([])


def test_voice_annotation_handler_emits_agent_task_ready():
    handler = VoiceAnnotationHandler(
        main_window_ref=install_voice_project(SimpleNamespace()),
        settings_manager=SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    commands = []
    handler.agent_task_ready.connect(lambda delivery: commands.append(delivery.text))

    handler._request = VoiceRequest.create(handler.main_window_ref, VoiceAnnotationSessionKind.AGENT_TASK)
    handler._consume_completed_text("Сделай текущий элемент дочерним предыдущему")
    _APP.processEvents()

    assert commands == ["Сделай текущий элемент дочерним предыдущему"]
    assert handler.current_request is None
    assert handler.current_session_kind() == ""

    handler.deleteLater()
    _APP.processEvents()


def test_voice_annotation_handler_command_session_does_not_emit_annotation():
    handler = VoiceAnnotationHandler(
        main_window_ref=install_voice_project(SimpleNamespace()),
        settings_manager=SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    commands = []
    annotations = []
    handler.agent_task_ready.connect(lambda delivery: commands.append(delivery.text))
    handler.annotation_updated.connect(
        lambda delivery: annotations.append(delivery)
    )

    handler._request = VoiceRequest.create(handler.main_window_ref, VoiceAnnotationSessionKind.AGENT_TASK)
    handler._consume_completed_text("это команда")
    _APP.processEvents()

    assert commands == ["это команда"]
    assert annotations == []
    assert handler.get_target_element_id() is None
    assert handler.current_session_kind() == ""

    handler.deleteLater()
    _APP.processEvents()



def test_voice_annotation_handler_routes_generic_text_input_without_annotation():
    handler = VoiceAnnotationHandler(
        main_window_ref=install_voice_project(SimpleNamespace()),
        settings_manager=SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    text_inputs = []
    annotations = []
    handler.text_input_ready.connect(lambda delivery: text_inputs.append(delivery.text))
    handler.annotation_updated.connect(
        lambda delivery: annotations.append(delivery)
    )

    handler._request = VoiceRequest.create(handler.main_window_ref, VoiceAnnotationSessionKind.TEXT_INPUT)
    handler._consume_completed_text("Frames from line A")
    _APP.processEvents()

    assert text_inputs == ["Frames from line A"]
    assert annotations == []
    assert handler.current_session_kind() == ""

    handler.deleteLater()
    _APP.processEvents()


def test_generic_text_widget_is_hosted_by_modal_dialog_and_restored(monkeypatch):
    class _Handle:
        session_id = "modal-text-session"
        state = VoiceSessionState.LISTENING

        def __init__(self, consumer_request_id):
            self.request = SimpleNamespace(consumer_request_id=consumer_request_id)

        @staticmethod
        def finish_input():
            return True

        @staticmethod
        def cancel():
            return True

    class _VoiceWidget(QWidget):
        recognition_error = Signal(str)
        voice_session_started = Signal(object)
        voice_session_terminal = Signal(object)
        annotation_finalize_requested = Signal()
        annotation_cancelled = Signal()

        def __init__(self, parent=None, **_kwargs):
            super().__init__(parent)
            self._text = ""
            self._placement_helper = WidgetPositioningHelper.install(self)
            self.recognition_error.connect(
                self._show_runtime_recognition_error_dialog
            )

        @staticmethod
        def _show_runtime_recognition_error_dialog(_message):
            return None

        def set_voice_session_text(self, text):
            self._text = str(text)

        def get_annotation_text(self):
            return self._text

        def start_voice_session(self, *, consumer_request_id=None):
            assert consumer_request_id.startswith("selector:text_input:")
            handle = _Handle(consumer_request_id)
            self.voice_session_started.emit(handle)
            return handle

        def reset_voice_session_ui(self, *, hide_widget=True):
            if hide_widget:
                self.hide()

    monkeypatch.setattr(adapter_mod, "FullVoiceAnnotationWidget", _VoiceWidget)
    main_window = install_voice_project(QWidget())
    dialog = QDialog(main_window)
    handler = VoiceAnnotationHandler(
        main_window_ref=main_window,
        settings_manager=SimpleNamespace(),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    cancelled = []
    handler.text_input_cancelled.connect(cancelled.append)

    request = VoiceRequest.create(main_window, VoiceAnnotationSessionKind.TEXT_INPUT)
    assert handler.start_text_input(
        QPoint(4, 5), request=request,
        initial_text="Existing text",
        host_widget=dialog,
    )
    assert handler.widget.parentWidget() is dialog
    assert handler.widget._placement_helper.parent is dialog

    dialog.reject()
    _APP.processEvents()

    assert cancelled == [request]
    assert handler.widget.parentWidget() is main_window
    assert handler.widget._placement_helper.parent is main_window

    handler.cleanup_resources()
    handler.deleteLater()
    dialog.deleteLater()
    main_window.deleteLater()
    _APP.processEvents()
