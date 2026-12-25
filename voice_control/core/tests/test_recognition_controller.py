import logging
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from voice_control.core.recognition_controller import RecognitionController
from voice_control.voice_annotation_widget import VoiceAnnotationWidget


class _Emitter:
    def __init__(self):
        self.messages = []

    def emit(self, message):
        self.messages.append(message)


class _Model:
    def __init__(self):
        self.is_recognizing = True
        self.current_text = "stale text"
        self.error_message = ""
        self.annotation_emitted_once = False


class _TextEdit:
    def __init__(self):
        self.focused = False

    def setFocus(self):
        self.focused = True


class _View:
    def __init__(self):
        self.error_states = []
        self.text_edit = _TextEdit()
        self.text_visible = False
        self.placeholder = ""

    def show_text_edit(self, visible):
        self.text_visible = bool(visible)

    def set_error_state(self, has_error):
        self.error_states.append(bool(has_error))

    def get_text_edit_widget(self):
        return self.text_edit

    def set_placeholder_text(self, text):
        self.placeholder = text


class _Owner:
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self._finalize_after_recognition = True
        self.recognition_error = _Emitter()
        self.emit_and_hide_calls = 0
        self.finish_failed_calls = 0

    def _emit_and_hide(self):
        self.emit_and_hide_calls += 1

    def _finish_failed_recognition_without_emit(self):
        self.finish_failed_calls += 1


def _ensure_app():
    return QApplication.instance() or QApplication([])


def test_recognition_error_finalize_does_not_emit_result_text():
    _ensure_app()
    owner = _Owner()
    model = _Model()
    view = _View()
    controller = RecognitionController(owner, lambda: None, view, model)

    controller._on_recognition_error("quota exceeded")

    assert owner.emit_and_hide_calls == 0
    assert owner.finish_failed_calls == 1
    assert owner._finalize_after_recognition is False
    assert owner.recognition_error.messages == ["quota exceeded"]
    assert model.current_text == "stale text"
    assert view.error_states[-1] is True


def test_unsuccessful_result_finalize_does_not_emit_result_text():
    _ensure_app()
    owner = _Owner()
    model = _Model()
    view = _View()
    controller = RecognitionController(owner, lambda: None, view, model)

    controller._on_recognition_result(
        {
            "success": False,
            "error": "Speech transcription failed [status=quota]",
        }
    )

    assert owner.emit_and_hide_calls == 0
    assert owner.finish_failed_calls == 1
    assert owner._finalize_after_recognition is False
    assert owner.recognition_error.messages == [
        "Speech transcription failed [status=quota]"
    ]
    assert model.current_text == "stale text"
    assert view.error_states[-1] is True


def test_successful_result_finalize_still_emits_result_text():
    _ensure_app()
    owner = _Owner()
    model = _Model()
    view = _View()
    controller = RecognitionController(owner, lambda: None, view, model)

    controller._on_recognition_result({"success": True, "text": "recognized text"})

    assert owner.emit_and_hide_calls == 1
    assert owner.finish_failed_calls == 0
    assert owner._finalize_after_recognition is False
    assert model.current_text == "recognized text"
    assert model.error_message == ""
    assert view.error_states[-1] is False


def test_widget_error_handler_does_not_write_error_to_annotation_text():
    view = _View()
    model = SimpleNamespace(current_text="recognized before error")
    widget = SimpleNamespace(
        view=view,
        model=model,
        tr=lambda text: text,
    )

    VoiceAnnotationWidget._on_model_error_message_changed(
        widget,
        "Ошибка распознавания: quota",
    )

    assert model.current_text == "recognized before error"
    assert view.text_visible is True
    assert view.error_states[-1] is True
    assert "Ошибка распознавания" in view.placeholder
