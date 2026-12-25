import logging
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, Qt
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from voice_control.core.recognition_controller import RecognitionController
from voice_control.utils.focus_handler import FocusHandler
from voice_control.ui.yandex_credentials_notifier import check_and_notify
from voice_control.voice_annotation_widget import VoiceAnnotationWidget

_APP = QApplication.instance() or QApplication([])


class _FakeButton:
    def __init__(self):
        self.enabled = True
        self.text = ""

    def setEnabled(self, value):
        self.enabled = value

    def setText(self, value):
        self.text = value


@pytest.mark.parametrize("open_settings", (False, True))
def test_voice_annotation_prompt_waits_for_explicit_settings_click(
    qtbot, open_settings
):
    calls = []
    widget = QWidget()
    qtbot.addWidget(widget)
    widget._opening_settings_in_progress = False
    widget._recognizer_warning_shown = False
    widget.open_settings_dialog = lambda: calls.append("opened")

    VoiceAnnotationWidget._show_recognizer_settings_prompt(
        widget,
        icon=QMessageBox.Icon.Warning,
        title="warn",
        text="body",
    )
    (dialog,) = widget._non_blocking_dialogs
    assert widget._recognizer_warning_shown is True
    assert not dialog.isModal() and calls == []
    if open_settings:
        (button,) = [
            b
            for b in dialog.buttons()
            if dialog.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole
        ]
        button.click()
    else:
        dialog.close()
    assert calls == (["opened"] if open_settings else [])
    assert not widget._non_blocking_dialogs


def test_voice_annotation_measures_until_real_audio_start(monkeypatch):
    widget = SimpleNamespace(
        _voice_invoked_at=100.0,
    )
    monkeypatch.setattr(
        "voice_control.voice_annotation_widget.time.perf_counter",
        lambda: 100.501,
    )

    VoiceAnnotationWidget._on_actual_audio_recording_started(widget)

    assert widget._voice_invoked_at is None


def test_voice_widget_has_no_legacy_microphone_prewarm_override():
    assert not hasattr(
        VoiceAnnotationWidget,
        "_normalize_microphone_prewarm_mode_override",
    )
    assert not hasattr(VoiceAnnotationWidget, "set_microphone_prewarm_mode")


def test_voice_widget_prefers_the_runtime_owned_settings_adapter():
    raw_backend = object()
    runtime_backend = object()

    resolved = VoiceAnnotationWidget._resolve_settings_backend(
        SimpleNamespace(settings_adapter=runtime_backend),
        raw_backend,
    )

    assert resolved is runtime_backend


def test_voice_annotation_settings_close_keeps_warning_if_recognizer_missing():
    widget = SimpleNamespace(
        tr=lambda text: text,
        settings_window=object(),
        recognizer=None,
        _recognizer_warning_shown=True,
        _opening_settings_in_progress=True,
        _was_hidden_for_settings=False,
        show=lambda: None,
        activateWindow=lambda: None,
    )

    def _load_recognizer():
        widget.recognizer = None

    widget.load_recognizer = _load_recognizer

    VoiceAnnotationWidget._on_settings_closed(widget)

    assert widget.recognizer is None
    assert widget.settings_window is None
    assert widget._opening_settings_in_progress is False
    assert widget._recognizer_warning_shown is True


def test_voice_settings_button_never_starts_idle_streaming_session():
    callbacks = []
    widget = SimpleNamespace(
        _has_active_session_runtime=lambda: False,
        model=SimpleNamespace(is_recording=False, is_recognizing=False),
        open_settings_dialog=lambda: callbacks.append("opened"),
        _toggle_recording=lambda: callbacks.append("toggled"),
    )

    VoiceAnnotationWidget._on_settings_button_clicked(widget)

    assert callbacks == ["opened"]


def test_voice_settings_button_cancels_batch_before_opening_dialog():
    callbacks = []
    widget = SimpleNamespace(
        _has_active_session_runtime=lambda: False,
        model=SimpleNamespace(is_recording=True, is_recognizing=False),
        streaming_controller=SimpleNamespace(is_streaming_active=lambda: False),
        discard_current_recording_result=lambda: callbacks.append("discard"),
        stop_recording=lambda: callbacks.append("stop"),
        open_settings_dialog=lambda: callbacks.append("opened"),
    )

    VoiceAnnotationWidget._on_settings_button_clicked(widget)

    assert callbacks == ["discard", "stop", "opened"]


def test_voice_annotation_widget_detects_google_streaming_mode():
    widget = SimpleNamespace(
        settings_manager=SimpleNamespace(
            get_setting=lambda key, default=None, expected_type=None: {
                "voice_recognition.recognizer_type": "google",
                "voice_recognition.google": {
                    "mode": "streaming",
                    "use_backend": False,
                },
                "voice_recognition.streaming": {
                    "target_chunk_ms": 450,
                },
            }.get(key, default)
        )
    )

    assert VoiceAnnotationWidget._is_streaming_mode_selected(widget) is True


def test_voice_annotation_widget_empty_audio_tuple_does_not_start_recognition():
    recognition_calls = []
    widget = SimpleNamespace(
        audio_capture=SimpleNamespace(
            get_recorded_data=lambda: (b"", 16000, 1, 2),
        ),
        model=SimpleNamespace(
            is_recording=True,
            auto_recognition_enabled=True,
            current_text="",
            error_message="",
        ),
        recognition_controller=SimpleNamespace(
            recognize_audio_data=lambda audio_data: recognition_calls.append(audio_data)
        ),
        _discard_recording_on_stop=False,
        _finalize_after_recognition=False,
        _is_streaming_mode_selected=lambda: False,
        tr=lambda text: text,
    )

    VoiceAnnotationWidget._on_recording_stopped(widget)

    assert widget.model.is_recording is False
    assert recognition_calls == []
    assert widget.model.error_message == ""
    assert widget._finalize_after_recognition is False


def test_voice_annotation_widget_cancelled_recording_does_not_start_recognition():
    recognition_calls = []
    widget = SimpleNamespace(
        audio_capture=SimpleNamespace(
            get_recorded_data=lambda: (b"audio", 16000, 1, 2),
        ),
        model=SimpleNamespace(
            is_recording=True,
            auto_recognition_enabled=True,
            current_text="",
            error_message="",
        ),
        recognition_controller=SimpleNamespace(
            recognize_audio_data=lambda audio_data: recognition_calls.append(audio_data)
        ),
        _discard_recording_on_stop=True,
        _finalize_after_recognition=True,
        _is_streaming_mode_selected=lambda: False,
        tr=lambda text: text,
    )

    VoiceAnnotationWidget._on_recording_stopped(widget)

    assert widget.model.is_recording is False
    assert recognition_calls == []
    assert widget._discard_recording_on_stop is False
    assert widget._finalize_after_recognition is False


def test_voice_annotation_widget_exposes_public_presenter_state_contract():
    hidden = []
    reset_calls = []
    widget = SimpleNamespace(
        model=SimpleNamespace(
            is_recording=True,
            is_recognizing=False,
            annotation_emitted_once=False,
            current_text=" recognized ",
            error_message="quota exceeded",
        ),
        view=SimpleNamespace(
            clear_text_edit=lambda: None,
            show_text_edit=lambda visible: None,
        ),
        _session_final_text="recognized",
        _reset_recording_pause_state=lambda: reset_calls.append("pause"),
        _detach_runtime_waveform_buffer=lambda: reset_calls.append("waveform"),
        hide=lambda: hidden.append(True),
    )

    assert VoiceAnnotationWidget.is_recording_active(widget) is True
    assert VoiceAnnotationWidget.is_recognizing_active(widget) is False
    assert VoiceAnnotationWidget.has_recognition_error(widget) is True

    VoiceAnnotationWidget.mark_annotation_consumed(widget)
    assert widget.model.annotation_emitted_once is True

    VoiceAnnotationWidget.reset_annotation_state(widget, hide_widget=True)

    assert widget.model.is_recording is False
    assert widget.model.is_recognizing is False
    assert widget.model.annotation_emitted_once is False
    assert widget.model.current_text == ""
    assert widget.model.error_message == ""
    assert widget._session_final_text == ""
    assert hidden == [True]
    assert reset_calls == ["pause", "waveform"]


def test_voice_host_consumers_do_not_reach_into_presenter_internals():
    root = Path(__file__).resolve().parents[1]
    consumer_paths = (
        root
        / "screen_selector"
        / "selector"
        / "integrations"
        / "voice"
        / "voice_annotation_adapter.py",
    )
    forbidden = (
        "self.widget.model",
        'getattr(self.widget, "model"',
        "self.widget._finalize_annotation",
        "self.widget._emit_and_hide",
        "self.widget._set_annotation_text",
    )

    for path in consumer_paths:
        source = path.read_text(encoding="utf-8")
        for fragment in forbidden:
            assert fragment not in source, f"{path}: private voice access {fragment}"


def test_yandex_credentials_notifier_skips_dialog_in_backend_mode(monkeypatch):
    class _ForbiddenMessageBox:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("dialog should not be shown in backend mode")

    monkeypatch.setattr(
        "voice_control.ui.yandex_credentials_notifier.QMessageBox",
        _ForbiddenMessageBox,
    )

    settings_manager = SimpleNamespace(
        get_setting=lambda key, default=None, expected_type=None: {
            "voice_recognition.yandex": {
                "use_backend": True,
                "mode": "sdk",
                "auth_method": "api",
            }
        }.get(key, default)
    )

    assert check_and_notify(SimpleNamespace(), settings_manager, lambda: None) is False


def test_focus_handler_load_settings_works_without_widget_qcoreapplication_attr():
    handler = FocusHandler(
        SimpleNamespace(logger=logging.getLogger("test-focus-handler")),
        SimpleNamespace(
            get=lambda key, default=None: {
                "ui_behavior.auto_hide_on_focus_loss": False,
                "ui_behavior.focus_loss_scope": "any",
            }.get(key, default)
        ),
    )

    handler.load_settings()

    assert handler.auto_hide_on_focus_loss is False
    assert handler.focus_loss_scope == "any"


def test_recognition_controller_error_path_works_without_qcoreapplication_attr():
    emitted_errors = []
    view_calls = []
    owner = SimpleNamespace(
        logger=logging.getLogger("test-recognition-controller"),
        recognition_error=SimpleNamespace(
            emit=lambda message: emitted_errors.append(message)
        ),
        _finalize_after_recognition=False,
    )
    view = SimpleNamespace(show_text_edit=lambda visible: view_calls.append(visible))
    model = SimpleNamespace(is_recognizing=True, error_message=None)

    controller = RecognitionController(owner, lambda: None, view, model)
    controller._on_recognition_error("boom")

    assert model.is_recognizing is False
    assert model.error_message == "Ошибка распознавания: boom"
    assert view_calls == [True]
    assert emitted_errors == ["boom"]


def test_recognition_controller_ignores_empty_audio_tuple_before_worker_start():
    view_calls = []
    owner = SimpleNamespace(logger=logging.getLogger("test-recognition-controller"))
    view = SimpleNamespace(
        show_text_edit=lambda visible: view_calls.append(("show", visible)),
        setMinimumHeight=lambda height: view_calls.append(("height", height)),
        resize=lambda width, height: view_calls.append(("resize", width, height)),
        width=lambda: 100,
        set_placeholder_text=lambda text: view_calls.append(("placeholder", text)),
    )
    model = SimpleNamespace(is_recognizing=True, error_message=None)

    controller = RecognitionController(
        owner,
        lambda: SimpleNamespace(recognize_audio_data=lambda *_args: None),
        view,
        model,
    )
    controller.recognize_audio_data((b"", 16000, 1, 2))

    assert model.is_recognizing is False
    assert model.error_message is None
    assert view_calls == []


def test_recognition_controller_is_qobject_for_queued_worker_signals():
    controller = RecognitionController(
        SimpleNamespace(),
        lambda: None,
        SimpleNamespace(),
        SimpleNamespace(),
    )

    assert isinstance(controller, QObject)


def test_voice_controllers_do_not_use_missing_qcoreapplication_attr():
    checked_files = [
        Path("voice_control/core/recognition_controller.py"),
        Path("voice_control/streaming/voice_streaming_controller.py"),
    ]

    for path in checked_files:
        assert "self.QCoreApplication.translate" not in path.read_text(encoding="utf-8")
