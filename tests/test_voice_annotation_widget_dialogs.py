import logging
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFocusEvent
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from voice_control.session import (
    SessionTerminal,
    VoiceEventMetadata,
    VoiceFailure,
    VoiceFailureCode,
    VoiceSessionMode,
    VoiceSessionState,
    VoiceTerminalStatus,
    VOSK_CAPABILITY_DESCRIPTORS,
)
from voice_control.utils.focus_handler import FocusHandler
from voice_control.ui.yandex_credentials_notifier import check_and_notify
from voice_control.voice_annotation_widget import VoiceAnnotationWidget

_APP = QApplication.instance() or QApplication([])


@pytest.fixture
def voice_runtime():
    return SimpleNamespace(
        settings_adapter=SimpleNamespace(
            get_setting=lambda key, default=None, expected_type=None: default,
        ),
        capability_descriptors=VOSK_CAPABILITY_DESCRIPTORS,
        get_quick_selection_availability=lambda: {},
    )


@pytest.fixture
def voice_widget(qtbot, voice_runtime):
    widget = VoiceAnnotationWidget(session_runtime=voice_runtime)
    qtbot.addWidget(widget)
    return widget


@pytest.mark.parametrize("open_settings", (False, True))
def test_voice_annotation_prompt_waits_for_explicit_settings_click(
    voice_widget, open_settings
):
    calls = []
    widget = voice_widget
    widget.open_settings_dialog = lambda: calls.append("opened")
    widget.recognition_error.emit("provider failure")
    (dialog,) = widget._non_blocking_dialogs
    assert dialog.informativeText() == "provider failure"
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


def test_voice_annotation_measures_session_readiness(monkeypatch):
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


def test_voice_settings_button_never_starts_idle_streaming_session(voice_widget):
    calls = []
    voice_widget.open_settings_dialog = lambda: calls.append("opened")
    voice_widget._session_runtime.start_session = lambda **kwargs: calls.append("started")
    voice_widget.view.settings_button_clicked.emit()
    assert calls == ["opened"]


def _start_annotation(widget, calls, *, status=VoiceTerminalStatus.COMPLETED_EMPTY,
                      session_id="first", text=""):
    handle = SimpleNamespace(
        session_id=session_id,
        request=SimpleNamespace(consumer_request_id="annotation"),
        state=VoiceSessionState.LISTENING,
    )

    def subscribe(callback):
        handle.deliver = callback
        return SimpleNamespace(cancel=lambda: calls.append("unbound"))

    def stop(result):
        calls.append(result.value)
        handle.state = VoiceSessionState(result.value)
        failure = (
            VoiceFailure(VoiceFailureCode.RECOGNITION_FAILED, "quota exceeded")
            if result is VoiceTerminalStatus.FAILED else None
        )
        handle.deliver(SessionTerminal(
            metadata=VoiceEventMetadata(
                session_id=handle.session_id, consumer_request_id="annotation",
                sequence=1, occurred_at=1.0, provider_id="vosk", mode=VoiceSessionMode.BATCH,
            ),
            status=result,
            failure=failure,
            final_text=text if result is VoiceTerminalStatus.COMPLETED else "",
        ))
        return True

    handle.subscribe = subscribe
    handle.cancel = lambda: stop(VoiceTerminalStatus.CANCELLED)
    handle.finish_input = lambda: stop(status)
    widget._session_runtime.start_session = lambda **kwargs: handle
    assert widget.start_voice_session(consumer_request_id="annotation") is handle
    widget.model.is_recording = True
    assert widget.recording_timer.isActive()
    return handle


@pytest.mark.parametrize("action", ["settings", "close", "finish"])
def test_voice_widget_only_stops_the_bound_session(voice_widget, qtbot, action):
    widget = voice_widget
    calls = []
    terminals = []
    _start_annotation(widget, calls)
    widget.open_settings_dialog = lambda: calls.append("settings")
    widget.annotation_ready.connect(lambda text: calls.append("sent"))
    widget.voice_session_terminal.connect(terminals.append)

    if action == "settings":
        widget.view.settings_button_clicked.emit()
        expected = ["cancelled", "settings"]
    elif action == "close":
        widget.view.close_button_clicked.emit()
        widget.close()
        expected = ["cancelled"]
    else:
        widget.stop_recording(finalize_after=True)
        expected = ["completed_empty"]

    # The handle has stopped. Qt has not delivered its terminal event yet.
    assert widget.is_recording_active()
    widget.stop_recording()
    assert widget.is_recording_active()
    assert not widget.recording_timer.isActive()
    qtbot.waitUntil(lambda: len(terminals) == 1)
    assert calls == [*expected, "unbound"]
    assert not widget.is_recording_active()
    assert not widget.has_recognition_error()


def _lose_focus(widget, reason=Qt.FocusReason.OtherFocusReason):
    QApplication.sendEvent(widget, QFocusEvent(QEvent.Type.FocusOut, reason))


@pytest.mark.parametrize("status", [VoiceTerminalStatus.COMPLETED, VoiceTerminalStatus.FAILED])
def test_focus_loss_finishes_the_annotation_and_never_sends_stale_text(
    voice_widget, qtbot, status,
):
    widget = voice_widget
    widget.settings_manager.get_setting = lambda key, default=None, **kwargs: (
        "any" if key == "ui_behavior.focus_loss_scope" else default
    )
    widget.show()
    calls, annotations, errors = [], [], []
    widget.annotation_ready.connect(annotations.append)
    widget.recognition_error.connect(errors.append)
    _start_annotation(widget, calls, status=status, text="recognized")
    widget.model.current_text = "stale"
    with qtbot.waitSignal(widget.voice_session_terminal):
        _lose_focus(widget, Qt.FocusReason.MouseFocusReason)
    assert widget.isHidden()
    assert calls == [status.value, "unbound"]
    if status is VoiceTerminalStatus.COMPLETED:
        assert annotations == ["recognized"]
        assert errors == []
    else:
        assert annotations == []
        assert errors == ["quota exceeded"]
        assert widget.model.current_text == "stale"
        assert widget.has_recognition_error()
        assert widget.view.text_edit.placeholderText()
        (dialog,) = widget._non_blocking_dialogs
        dialog.close()


@pytest.mark.parametrize("in_settings", [False, True])
def test_selector_focus_loss_respects_the_settings_panel(qtbot, voice_runtime, in_settings):
    host = QWidget()
    host.setObjectName("screen_selector_settings" if in_settings else "screen_selector")
    qtbot.addWidget(host)
    widget = VoiceAnnotationWidget(host, session_runtime=voice_runtime)
    host.show()
    calls = []
    _start_annotation(widget, calls)
    if in_settings:
        _lose_focus(widget)
        assert calls == []
        assert widget.isVisible()
        widget.close()
        assert calls == ["cancelled"]
    else:
        with qtbot.waitSignal(widget.voice_session_terminal):
            _lose_focus(widget)
        assert calls == ["completed_empty", "unbound"]
        assert widget.isHidden()


@pytest.mark.parametrize("context", ["disabled", "outside_selector", "message"])
def test_focus_loss_leaves_recording_in_protected_context(voice_widget, context):
    widget = voice_widget
    settings = {
        "ui_behavior.auto_hide_on_focus_loss": context != "disabled",
        "ui_behavior.focus_loss_scope": "screen_selector_only" if context == "outside_selector" else "any",
    }
    widget.settings_manager.get_setting = lambda key, default=None, **kwargs: settings.get(key, default)
    widget.set_message_mode(context == "message")
    widget.show()
    calls = []
    _start_annotation(widget, calls)
    _lose_focus(widget)
    assert widget.has_active_voice_session()
    assert widget.view.message_mode == (context == "message")
    assert widget.isVisible()
    assert calls == []
    widget.close()
    assert calls == ["cancelled"]


def test_delayed_focus_loss_cannot_finish_a_replacement_session(voice_widget, qtbot):
    widget = voice_widget
    widget.settings_manager.get_setting = lambda key, default=None, **kwargs: (
        "any" if key == "ui_behavior.focus_loss_scope" else default
    )
    widget.show()
    calls = []
    _start_annotation(widget, calls)
    _lose_focus(widget, Qt.FocusReason.MouseFocusReason)
    with qtbot.waitSignal(widget.voice_session_terminal):
        widget.view.close_button_clicked.emit()
    assert calls == ["cancelled", "unbound"]
    widget.show()
    _start_annotation(widget, calls, session_id="second")
    # Deliver the original deferred click before checking the replacement.
    marker = QTimer(widget)
    marker.setSingleShot(True)
    with qtbot.waitSignal(marker.timeout):
        marker.start(180)
    assert calls == ["cancelled", "unbound"]
    assert widget.has_active_voice_session()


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
