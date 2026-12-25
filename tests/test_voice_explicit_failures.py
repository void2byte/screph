from __future__ import annotations

from pathlib import Path
import threading
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QWidget

from voice_control.recognizer_loader.errors import (
    RecognizerCapabilityUnavailableError,
)
from voice_control.recognizer_loader import google_loader
from voice_control.ui import recognition_tab as recognition_tab_module
from voice_control.ui import settings_tab as settings_tab_module
from voice_control.ui.session_event_bridge import VoiceSessionEventBridge
from voice_control.utils.cooperative_loader_worker import (
    CooperativeLoaderWorker,
)


_APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize(
    ("status_name", "valid"),
    [("NOT_FOUND", True), ("UNAUTHENTICATED", False), ("UNAVAILABLE", False),
     ("DEADLINE_EXCEEDED", False), ("PERMISSION_DENIED", False)],
)
def test_yandex_key_probe_closes_channel_and_rejects_rpc_failures(
    monkeypatch, status_name, valid
):
    import grpc
    from yandex.cloud.ai.stt.v3 import stt_service_pb2_grpc
    from voice_control.ui.settings_tabs.yandex_settings_tab import YandexKeyValidator

    closed = []

    class Channel:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            closed.append(True)

    class RpcFailure(grpc.RpcError):
        def code(self):
            return getattr(grpc.StatusCode, status_name)

    def recognize(*_args, **_kwargs):
        raise RpcFailure()

    monkeypatch.setattr(grpc, "secure_channel", lambda *_args: Channel())
    monkeypatch.setattr(
        stt_service_pb2_grpc, "AsyncRecognizerStub",
        lambda _channel: SimpleNamespace(GetRecognition=recognize),
    )
    validator = YandexKeyValidator("test-key")
    results = []
    validator.finished.connect(lambda *args: results.append(args))
    validator.run()
    assert len(results) == 1
    assert results[0][0] is valid
    assert closed == [True]


def test_model_loading_worker_is_daemon_cooperative_and_bounded():
    entered = threading.Event()
    release = threading.Event()

    class BlockingLoader(CooperativeLoaderWorker):
        def __init__(self):
            super().__init__(worker_name="BoundedVoiceLoaderTest")

        def run(self):
            entered.set()
            release.wait(timeout=5.0)

    first = BlockingLoader()
    second = BlockingLoader()
    try:
        first.start()
        assert entered.wait(timeout=1.0)
        assert first._worker_thread is not None
        assert first._worker_thread.daemon is True

        with pytest.raises(RuntimeError, match="still running"):
            second.start()

        first.requestInterruption()
        assert first.isInterruptionRequested() is True
    finally:
        release.set()
        assert first.wait(1000) is True


@pytest.mark.parametrize(
    ("config", "class_name", "import_error_name", "capability"),
    [
        (
            {"mode": "sdk", "use_backend": True},
            "GoogleBackendRecognizer",
            "_GOOGLE_BACKEND_IMPORT_ERROR",
            "backend",
        ),
        (
            {"mode": "streaming", "use_backend": False},
            "GoogleStreamingRecognizer",
            "_GOOGLE_STREAMING_IMPORT_ERROR",
            "streaming",
        ),
        (
            {"mode": "async", "use_backend": False},
            "GoogleAsyncRecognizer",
            "_GOOGLE_ASYNC_IMPORT_ERROR",
            "async",
        ),
    ],
)
def test_google_loader_rejects_unavailable_requested_capability(
    monkeypatch,
    config,
    class_name,
    import_error_name,
    capability,
):
    local_sdk_calls = []
    import_error = ImportError(f"missing {capability} dependency")
    monkeypatch.setattr(google_loader, class_name, None)
    monkeypatch.setattr(google_loader, import_error_name, import_error)
    monkeypatch.setattr(
        google_loader,
        "GoogleSpeechRecognizer",
        lambda *args, **kwargs: local_sdk_calls.append((args, kwargs)),
    )

    with pytest.raises(RecognizerCapabilityUnavailableError) as exc_info:
        google_loader.create_google_recognizer(config)

    error = exc_info.value
    assert error.code == "voice.recognizer_capability_unavailable"
    assert error.recognizer == "google"
    assert error.capability == capability
    assert f"missing {capability} dependency" in error.detail
    assert local_sdk_calls == []


def test_voice_settings_ui_accepts_cloud_without_legacy_runtime_instance():
    hint = SimpleNamespace(text="")
    hint.setText = lambda value: setattr(hint, "text", value)
    saved = []
    settings_widget = SimpleNamespace(
        is_valid=lambda *, show_message=True: True,
        get_settings=lambda: {"mode": "sdk", "use_backend": True},
    )
    host = SimpleNamespace(
        _live_apply_timer=SimpleNamespace(stop=lambda: None),
        recognizer_type_combo=SimpleNamespace(currentData=lambda: "google"),
        settings_widgets={"google": settings_widget},
        recognizer=object(),
        apply_hint_label=hint,
        save_settings=lambda **_kwargs: saved.append(True),
        settings_applied=SimpleNamespace(emit=lambda value: saved.append(value)),
        tr=lambda text: text,
    )

    result = settings_tab_module.SettingsTabRecognizer.apply_settings(host)

    assert result is True
    assert host.recognizer is None
    assert "следующего сеанса распознавания" in hint.text
    assert saved == [True, None]


class _Settings:
    def get_setting(self, _key, default=None, expected_type=None):
        if expected_type is not None and default is not None:
            return expected_type(default)
        return default

    def set_setting(self, _key, _value):
        return True


class _WorkingVoiceWidget(QWidget):
    annotation_ready = Signal(str)
    voice_session_started = Signal(object)
    voice_session_terminal = Signal(object)

    def __init__(
        self,
        parent=None,
        *,
        settings_manager=None,
        session_runtime=None,
    ):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.session_runtime = session_runtime


class _ActiveVoiceSessionHandle:
    session_id = "recognition-tab-session"

    def __init__(self):
        self.cancel_calls = 0

    def cancel(self):
        self.cancel_calls += 1
        return True


def test_session_event_bridge_unsubscribes_when_receiver_is_destroyed():
    class _Subscription:
        def __init__(self):
            self.cancel_calls = 0

        def cancel(self):
            self.cancel_calls += 1

    subscription = _Subscription()
    handle = SimpleNamespace(
        subscribe=lambda _callback: subscription,
    )
    receiver = QWidget()
    bridge = VoiceSessionEventBridge(receiver, lambda _event: None)
    bridge.bind(handle)

    shiboken6.delete(receiver)

    assert subscription.cancel_calls == 1


def test_recognition_tab_exposes_widget_failure_without_microphone_fallback(
    monkeypatch,
    tmp_path,
):
    def _fail(*_args, **_kwargs):
        raise RuntimeError("annotation dependency is unavailable")

    monkeypatch.setattr(
        "voice_control.voice_annotation_widget.VoiceAnnotationWidget",
        _fail,
    )
    monkeypatch.setattr(
        recognition_tab_module,
        "get_voice_runtime_file",
        lambda _name: tmp_path / "recognition-results",
    )

    tab = recognition_tab_module.RecognitionTab(
        _Settings(),
        session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    try:
        assert tab.voice_widget is None
        assert tab.voice_widget_error_label is not None
        assert "Голосовой ввод недоступен" in (
            tab.voice_widget_error_label.text()
        )
        assert "annotation dependency is unavailable" in (
            tab.voice_widget_error_label.text()
        )
        assert tab.retry_voice_widget_button is not None

        source = Path("voice_control/ui/recognition_tab.py").read_text(
            encoding="utf-8"
        )
        assert "MicrophoneControlWidget" not in source
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_recognition_tab_can_retry_the_same_requested_widget(
    monkeypatch,
    tmp_path,
):
    def _fail(*_args, **_kwargs):
        raise RuntimeError("temporary annotation failure")

    monkeypatch.setattr(
        "voice_control.voice_annotation_widget.VoiceAnnotationWidget",
        _fail,
    )
    monkeypatch.setattr(
        recognition_tab_module,
        "get_voice_runtime_file",
        lambda _name: tmp_path / "recognition-results",
    )

    tab = recognition_tab_module.RecognitionTab(
        _Settings(),
        session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    try:
        assert tab.voice_widget is None

        monkeypatch.setattr(
            "voice_control.voice_annotation_widget.VoiceAnnotationWidget",
            _WorkingVoiceWidget,
        )
        tab.retry_voice_widget_button.click()
        _APP.processEvents()

        assert isinstance(tab.voice_widget, _WorkingVoiceWidget)
        assert tab.voice_widget_error_label is None
        assert tab.retry_voice_widget_button is None
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_recognition_tab_destruction_cancels_its_active_session(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        "voice_control.voice_annotation_widget.VoiceAnnotationWidget",
        _WorkingVoiceWidget,
    )
    monkeypatch.setattr(
        recognition_tab_module,
        "get_voice_runtime_file",
        lambda _name: tmp_path / "recognition-results",
    )
    tab = recognition_tab_module.RecognitionTab(
        _Settings(),
        session_runtime=SimpleNamespace(is_enabled=lambda: True),
    )
    handle = _ActiveVoiceSessionHandle()
    tab.voice_widget.voice_session_started.emit(handle)

    shiboken6.delete(tab)

    assert handle.cancel_calls == 1
