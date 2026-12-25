from __future__ import annotations

import json
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from voice_control.session import (
    AudioFormat,
    AudioFrame,
    VoiceSessionMode,
    VoiceSessionRequest,
    build_provider_quick_selection_state,
    provider_selection_settings_payload,
)
from voice_control.session.adapters.google import GoogleProviderFactory
from voice_control.session.adapters.openai import OpenAIProviderFactory
from voice_control.session.adapters.yandex import (
    YandexProviderFactory,
    _YandexRuntime,
)
from voice_control.session.ports import ProviderCallbacks


def _request(provider_id, mode, *, options, sample_rate=16_000):
    return VoiceSessionRequest(
        consumer_request_id="test-request",
        provider_id=provider_id,
        mode=mode,
        language="ru-RU",
        audio_format=AudioFormat(sample_rate_hz=sample_rate),
        provider_options=options,
    )


def _callbacks(partials, finals, errors):
    return ProviderCallbacks(
        on_partial=partials.append,
        on_stable=lambda _text: None,
        on_segment_final=finals.append,
        on_error=errors.append,
    )


def _frame(payload=b"\x00\x00", *, sample_rate=16_000):
    audio_format = AudioFormat(sample_rate_hz=sample_rate)
    return AudioFrame(
        session_id="test-session",
        sequence=0,
        offset_frames=0,
        payload=payload,
        audio_format=audio_format,
    )


class _GoogleSpeech:
    class RecognitionConfig:
        class AudioEncoding:
            LINEAR16 = "LINEAR16"

        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class RecognitionAudio:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class StreamingRecognitionConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class StreamingRecognizeRequest:
        def __init__(self, **kwargs):
            self.kwargs = kwargs


class _GoogleClient:
    def __init__(self):
        self.transport = SimpleNamespace(close=lambda: None)
        self.stream_requests = []

    def recognize(self, **_kwargs):
        alternative = SimpleNamespace(transcript="batch text")
        return SimpleNamespace(
            results=[SimpleNamespace(alternatives=[alternative])]
        )

    def streaming_recognize(self, *, requests):
        self.stream_requests = list(requests)
        partial = SimpleNamespace(
            alternatives=[SimpleNamespace(transcript="live")],
            is_final=False,
        )
        final = SimpleNamespace(
            alternatives=[SimpleNamespace(transcript="live text")],
            is_final=True,
        )
        return [SimpleNamespace(results=[partial, final])]


def test_google_factory_supports_batch_and_streaming(tmp_path):
    credentials = tmp_path / "credentials.json"
    credentials.write_text("{}", encoding="utf-8")
    options = {"google_credentials_path": str(credentials)}

    batch_client = _GoogleClient()
    batch = GoogleProviderFactory(
        client_builder=lambda _options: (batch_client, _GoogleSpeech)
    ).create(
        _request("google", VoiceSessionMode.BATCH, options=options)
    )
    finals = []
    batch.start(_callbacks([], finals, []))
    result = batch.finish_input(
        captured_audio=b"\x00\x00",
        audio_format=AudioFormat(),
    )
    assert result.text == "batch text"
    assert finals == ["batch text"]
    batch.close()

    live_client = _GoogleClient()
    live = GoogleProviderFactory(
        client_builder=lambda _options: (live_client, _GoogleSpeech)
    ).create(
        _request("google", VoiceSessionMode.LIVE, options=options)
    )
    partials, finals, errors = [], [], []
    live.start(_callbacks(partials, finals, errors))
    live.submit_audio(_frame())
    result = live.finish_input(
        captured_audio=None,
        audio_format=AudioFormat(),
    )
    assert result.text == "live text"
    assert partials == ["live"]
    assert finals == ["live text"]
    assert errors == []
    assert "streaming_config" in live_client.stream_requests[0].kwargs
    assert "audio_content" in live_client.stream_requests[1].kwargs
    live.close()


class _YandexChannel:
    def close(self):
        return None


class _YandexGrpc:
    @staticmethod
    def ssl_channel_credentials():
        return object()

    @staticmethod
    def secure_channel(_endpoint, _credentials):
        return _YandexChannel()


class _YandexStub:
    requests = []
    metadata = ()

    def __init__(self, _channel):
        pass

    def RecognizeStreaming(self, requests, metadata):
        type(self).requests = list(requests)
        type(self).metadata = metadata
        return []


def test_yandex_factory_builds_official_v3_batch_request():
    from yandex.cloud.ai.stt.v3 import stt_pb2

    runtime = _YandexRuntime(
        grpc=_YandexGrpc,
        pb2=stt_pb2,
        stub_module=SimpleNamespace(RecognizerStub=_YandexStub),
    )
    session = YandexProviderFactory(
        runtime_loader=lambda: runtime
    ).create(
        _request(
            "yandex",
            VoiceSessionMode.BATCH,
            options={"api_key": "test-key", "model": "general"},
        )
    )
    session.start(_callbacks([], [], []))
    result = session.finish_input(
        captured_audio=b"\x00\x00",
        audio_format=AudioFormat(),
    )
    assert result.text == ""
    assert _YandexStub.requests[0].HasField("session_options")
    assert _YandexStub.requests[1].chunk.data == b"\x00\x00"
    assert ("authorization", "Api-Key test-key") in _YandexStub.metadata
    session.close()


class _RealtimeSocket:
    def __init__(self, *, transcript="live text"):
        self.events = queue.Queue()
        self.events.put(json.dumps({"type": "session.updated"}))
        self.sent = []
        self.closed = False
        self.transcript = transcript

    def send(self, payload):
        event = json.loads(payload)
        self.sent.append(event)
        if event["type"] == "input_audio_buffer.commit":
            self.events.put(
                json.dumps(
                    {
                        "type": (
                            "conversation.item."
                            "input_audio_transcription.delta"
                        ),
                        "item_id": "item-1",
                        "delta": "live ",
                    }
                )
            )
            self.events.put(
                json.dumps(
                    {
                        "type": (
                            "conversation.item."
                            "input_audio_transcription.completed"
                        ),
                        "item_id": "item-1",
                        "transcript": self.transcript,
                    }
                )
            )

    def recv(self, timeout=None):
        return self.events.get(timeout=timeout)

    def close(self):
        self.closed = True


def _live_session(provider_id, tmp_path):
    options = {"api_key": "test-key"}
    if provider_id == "google":
        credentials = tmp_path / "credentials.json"
        credentials.write_text("{}", encoding="utf-8")
        options = {"google_credentials_path": str(credentials)}
        client = _GoogleClient()
        factory = GoogleProviderFactory(
            client_builder=lambda _options: (client, _GoogleSpeech)
        )
    elif provider_id == "yandex":
        from yandex.cloud.ai.stt.v3 import stt_pb2

        factory = YandexProviderFactory(
            runtime_loader=lambda: _YandexRuntime(
                grpc=_YandexGrpc,
                pb2=stt_pb2,
                stub_module=SimpleNamespace(RecognizerStub=_YandexStub),
            )
        )
    else:
        socket = _RealtimeSocket()
        factory = OpenAIProviderFactory(
            websocket_connect=lambda _url, **_kwargs: socket
        )
    return factory.create(
        _request(
            provider_id,
            VoiceSessionMode.LIVE,
            options=options,
            sample_rate=24_000 if provider_id == "openai" else 16_000,
        )
    )


@pytest.mark.parametrize("provider_id", ["google", "yandex", "openai"])
def test_live_finish_drains_a_full_audio_queue(provider_id, tmp_path, monkeypatch):
    session = _live_session(provider_id, tmp_path)
    entered = threading.Event()
    release = threading.Event()
    method = "_send_loop" if provider_id == "openai" else "_run"
    run = getattr(session, method)

    def delayed_run():
        entered.set()
        assert release.wait(2)
        run()

    monkeypatch.setattr(session, method, delayed_run)
    errors = []
    session.start(_callbacks([], [], errors))
    try:
        assert entered.wait(2)
        for _ in range(session._QUEUE_LIMIT):
            session.submit_audio(_frame())
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(
                session.finish_input, captured_audio=None, audio_format=AudioFormat()
            )
            assert session._finishing.wait(2)
            release.set()
            result.result(timeout=3)
        assert session._queue.empty()
        assert errors == []
        if provider_id == "google":
            assert len(session._client.stream_requests) == session._QUEUE_LIMIT + 1
        elif provider_id == "yandex":
            assert len(_YandexStub.requests) == session._QUEUE_LIMIT + 1
        else:
            assert sum(
                event["type"] == "input_audio_buffer.append"
                for event in session._ws.sent
            ) == session._QUEUE_LIMIT
    finally:
        release.set()
        session.close()


@pytest.mark.parametrize("provider_id", ["google", "yandex"])
def test_live_cancel_reaches_rpc_created_after_cancel(provider_id, tmp_path, monkeypatch):
    session = _live_session(provider_id, tmp_path)
    entered = threading.Event()
    release = threading.Event()
    cancelled = threading.Event()
    rpc = SimpleNamespace(cancel=cancelled.set)

    def create_rpc(*_args, **_kwargs):
        entered.set()
        assert release.wait(2)
        return rpc

    if provider_id == "google":
        monkeypatch.setattr(session._client, "streaming_recognize", create_rpc)
    else:
        monkeypatch.setattr(session._stub, "RecognizeStreaming", create_rpc)
    session.start(_callbacks([], [], []))
    try:
        assert entered.wait(2)
        session.request_cancel()
        release.set()
        session.cancel()
        assert cancelled.is_set()
        assert not session._worker.is_alive()
    finally:
        release.set()
        session.close()


def test_openai_cancel_during_connect_closes_late_socket():
    entered = threading.Event()
    release = threading.Event()
    socket = _RealtimeSocket()

    def connect(*_args, **_kwargs):
        entered.set()
        assert release.wait(2)
        return socket

    session = OpenAIProviderFactory(websocket_connect=connect).create(
        _request(
            "openai", VoiceSessionMode.LIVE, sample_rate=24_000,
            options={"api_key": "test-key"},
        )
    )
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            start = executor.submit(session.start, _callbacks([], [], []))
            assert entered.wait(2)
            session.request_cancel()
            release.set()
            start.result(timeout=3)
        assert socket.closed
        assert socket.sent == []
        assert session._sender is None
    finally:
        release.set()
        session.close()


def test_openai_realtime_uses_append_commit_and_delta_events():
    socket = _RealtimeSocket()
    connections = []

    def connect(url, **kwargs):
        connections.append((url, kwargs))
        return socket

    factory = OpenAIProviderFactory(
        websocket_connect=connect
    )
    session = factory.create(
        _request(
            "openai",
            VoiceSessionMode.LIVE,
            sample_rate=24_000,
            options={
                "api_key": "test-key",
                "realtime_model": "gpt-live-transcribe",
                "delay": "low",
            },
        )
    )
    partials, finals, errors = [], [], []
    session.start(_callbacks(partials, finals, errors))
    session.submit_audio(_frame(sample_rate=24_000))
    result = session.finish_input(
        captured_audio=None,
        audio_format=AudioFormat(sample_rate_hz=24_000),
    )
    assert result.text == "live text"
    assert partials == ["live "]
    assert finals == ["live text"]
    assert errors == []
    assert connections[0][0] == (
        "wss://api.openai.com/v1/realtime?intent=transcription"
    )
    assert (
        socket.sent[0]["session"]["audio"]["input"]["transcription"]["model"]
        == "gpt-live-transcribe"
    )
    assert [event["type"] for event in socket.sent] == [
        "session.update",
        "input_audio_buffer.append",
        "input_audio_buffer.commit",
    ]
    session.close()


def test_openai_realtime_replaces_conversation_model_with_transcription_model():
    socket = _RealtimeSocket()
    connections = []

    def connect(url, **kwargs):
        connections.append((url, kwargs))
        return socket

    session = OpenAIProviderFactory(
        websocket_connect=connect
    ).create(
        _request(
            "openai",
            VoiceSessionMode.LIVE,
            sample_rate=24_000,
            options={
                "api_key": "test-key",
                "realtime_model": "gpt-realtime-2.1",
            },
        )
    )

    session.start(_callbacks([], [], []))

    assert connections[0][0] == (
        "wss://api.openai.com/v1/realtime?intent=transcription"
    )
    assert (
        socket.sent[0]["session"]["audio"]["input"]["transcription"]["model"]
        == "gpt-live-transcribe"
    )

    session.submit_audio(_frame(sample_rate=24_000))
    session.finish_input(
        captured_audio=None,
        audio_format=AudioFormat(sample_rate_hz=24_000),
    )
    session.close()


def test_openai_realtime_sends_context_and_reviews_suspicious_transcript():
    corrupt_text = "ไอจีน два три четыре пять 他 did it"
    socket = _RealtimeSocket(transcript=corrupt_text)
    calls = []
    client_closed = []

    class _Transcriptions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text="один два три четыре пять")

    client = SimpleNamespace(
        audio=SimpleNamespace(transcriptions=_Transcriptions()),
        close=lambda: client_closed.append(True),
    )
    session = OpenAIProviderFactory(
        websocket_connect=lambda _url, **_kwargs: socket,
        client_builder=lambda _api_key: client,
    ).create(
        _request(
            "openai",
            VoiceSessionMode.LIVE,
            sample_rate=24_000,
            options={
                "api_key": "test-key",
                "realtime_model": "gpt-live-transcribe",
                "delay": "high",
                "languages": ["ru"],
                "prompt": "Диктовка последовательности чисел.",
                "keywords": ["Screph", "OpenAI"],
                "final_review": "suspicious",
                "final_review_model": "gpt-transcribe",
            },
        )
    )
    finals = []
    session.start(_callbacks([], finals, []))
    session.submit_audio(_frame(sample_rate=24_000))

    result = session.finish_input(
        captured_audio=None,
        audio_format=AudioFormat(sample_rate_hz=24_000),
    )

    transcription = socket.sent[0]["session"]["audio"]["input"][
        "transcription"
    ]
    assert transcription == {
        "model": "gpt-live-transcribe",
        "delay": "high",
        "languages": ["ru"],
        "prompt": "Диктовка последовательности чисел.",
        "keywords": ["Screph", "OpenAI"],
    }
    assert finals == [corrupt_text]
    assert result.text == "один два три четыре пять"
    assert calls[0]["model"] == "gpt-transcribe"
    assert calls[0]["prompt"] == "Диктовка последовательности чисел."
    assert calls[0]["extra_body"] == {
        "languages": ["ru"],
        "keywords": ["Screph", "OpenAI"],
    }
    session.close()
    assert client_closed == [True]


def test_openai_realtime_skips_review_for_expected_script():
    socket = _RealtimeSocket(transcript="один два три четыре пять")
    client_builds = []
    session = OpenAIProviderFactory(
        websocket_connect=lambda _url, **_kwargs: socket,
        client_builder=lambda _api_key: client_builds.append(True),
    ).create(
        _request(
            "openai",
            VoiceSessionMode.LIVE,
            sample_rate=24_000,
            options={
                "api_key": "test-key",
                "languages": ["ru"],
                "final_review": "suspicious",
            },
        )
    )
    session.start(_callbacks([], [], []))
    session.submit_audio(_frame(sample_rate=24_000))

    result = session.finish_input(
        captured_audio=None,
        audio_format=AudioFormat(sample_rate_hz=24_000),
    )

    assert result.text == "один два три четыре пять"
    assert client_builds == []
    session.close()


def test_openai_realtime_explicit_empty_languages_keeps_auto_detection():
    socket = _RealtimeSocket()
    session = OpenAIProviderFactory(
        websocket_connect=lambda _url, **_kwargs: socket
    ).create(
        _request(
            "openai",
            VoiceSessionMode.LIVE,
            sample_rate=24_000,
            options={"api_key": "test-key", "languages": ()},
        )
    )
    session.start(_callbacks([], [], []))

    transcription = socket.sent[0]["session"]["audio"]["input"][
        "transcription"
    ]
    assert "languages" not in transcription

    session.submit_audio(_frame(sample_rate=24_000))
    session.finish_input(
        captured_audio=None,
        audio_format=AudioFormat(sample_rate_hz=24_000),
    )
    session.close()


def test_openai_batch_auto_uses_recommended_transcription_model():
    calls = []

    class _Transcriptions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(text="batch text")

    client = SimpleNamespace(
        audio=SimpleNamespace(transcriptions=_Transcriptions()),
        close=lambda: None,
    )
    session = OpenAIProviderFactory(
        client_builder=lambda _api_key: client
    ).create(
        _request(
            "openai",
            VoiceSessionMode.BATCH,
            options={"api_key": "test-key", "model": "auto"},
        )
    )
    finals = []
    session.start(_callbacks([], finals, []))

    result = session.finish_input(
        captured_audio=b"\x00\x00",
        audio_format=AudioFormat(),
    )

    assert result.text == "batch text"
    assert finals == ["batch text"]
    assert calls[0]["model"] == "gpt-transcribe"
    assert "language" not in calls[0]
    assert calls[0]["extra_body"] == {"languages": ["ru"]}
    session.close()


def test_litellm_batch_uses_frozen_provider_settings_and_records_usage():
    calls = []
    usage_events = []
    factory = OpenAIProviderFactory(
        litellm_transcribe=lambda **kwargs: calls.append(kwargs) or {
            "text": "recognized words",
            "usage": {"total_tokens": 12},
            "_hidden_params": {"response_cost": 0.012},
        },
        litellm_usage_sink=usage_events.append,
    )
    session = factory.create(_request(
        "openai", VoiceSessionMode.BATCH,
        options={
            "route": "litellm",
            "model": "groq/whisper-large-v3",
            "provider_api_key": "secret-key",
            "api_base": "https://example.test",
            "custom_llm_provider": "groq",
            "max_retries": 2,
        },
    ))
    finals = []
    session.start(_callbacks([], finals, []))

    result = session.finish_input(
        captured_audio=b"\x00\x00" * 16_000,
        audio_format=AudioFormat(),
    )

    assert result.text == "recognized words"
    assert finals == ["recognized words"]
    assert calls[0]["api_key"] == "secret-key"
    assert calls[0]["custom_llm_provider"] == "groq"
    assert calls[0]["max_retries"] == 2
    assert usage_events[0]["duration_seconds"] == 1
    assert usage_events[0]["cost_usd"] == 0.012
    assert "secret-key" not in repr(usage_events)


def test_provider_quick_selection_switches_current_cloud_provider():
    descriptors = GoogleProviderFactory().capability_descriptors
    availability = {
        "sdk": {"available": True},
        "streaming": {"available": True},
    }
    state = build_provider_quick_selection_state(
        provider_id="google",
        descriptors=descriptors,
        effective_setting="sdk",
        availability=availability,
    )

    selected = state.select("streaming", session_active=False)

    assert selected.effective_mode is VoiceSessionMode.LIVE
    assert provider_selection_settings_payload(
        "google",
        selected.effective_mode,
    ) == {
        "voice_recognition": {
            "recognizer_type": "google",
            "google": {"mode": "streaming"},
        }
    }


class _SettingsSnapshot:
    def __init__(self, values):
        self.values = values

    def get_setting(self, key, default=None, expected_type=None):
        del expected_type
        return self.values.get(key, default)


class _RequestCaptureService:
    def __init__(self):
        self.request = None

    def start_session(self, request):
        self.request = request
        return request


@pytest.mark.parametrize(
    ("provider_id", "mode_setting", "expected_mode", "expected_rate"),
    [
        ("google", "sdk", VoiceSessionMode.BATCH, 16_000),
        ("google", "streaming", VoiceSessionMode.LIVE, 16_000),
        ("yandex", "sdk", VoiceSessionMode.BATCH, 16_000),
        ("yandex", "streaming", VoiceSessionMode.LIVE, 16_000),
        ("openai", "batch", VoiceSessionMode.BATCH, 16_000),
        ("openai", "streaming", VoiceSessionMode.LIVE, 24_000),
    ],
)
def test_screph_runtime_materializes_provider_mode_snapshot(
    monkeypatch,
    provider_id,
    mode_setting,
    expected_mode,
    expected_rate,
):
    from voice_control import runtime_settings
    from voice_control.screph_integration.session_runtime import (
        ScrephVoiceSessionRuntime,
    )

    monkeypatch.setattr(
        runtime_settings,
        "_load_secret",
        lambda key, _env: "test-key" if key == "YANDEX_API_KEY" else "",
    )
    monkeypatch.setattr(
        "voice_control.utils.openai_speech.resolve_openai_voice_api_key",
        lambda **_kwargs: SimpleNamespace(api_key="test-key"),
    )
    provider_settings = {
        "mode": mode_setting,
        "use_backend": False,
    }
    if provider_id == "google":
        provider_settings.update(
            {
                "google_credentials_path": "credentials.json",
                "language": "ru-RU",
                "model": "default",
                "sample_rate": 16_000,
            }
        )
    elif provider_id == "yandex":
        provider_settings.update(
            {
                "auth_method": "api",
                "language_code": "ru-RU",
                "model": "general",
                "sample_rate_hertz": 16_000,
            }
        )
    else:
        provider_settings.update(
            {
                "model": "whisper-1",
                "realtime_model": "gpt-live-transcribe",
                "realtime_delay": "low",
                "realtime_languages": ["ru", "en"],
                "realtime_prompt": "Техническая диктовка.",
                "realtime_keywords": ["Screph"],
                "realtime_final_review": "always",
                "realtime_final_model": "gpt-transcribe",
                "language": "ru",
            }
        )
    snapshot = _SettingsSnapshot(
        {
            "voice_recognition.recognizer_type": provider_id,
            f"voice_recognition.{provider_id}": provider_settings,
            "voice_recognition.streaming": {
                "interim_results": True,
                "single_utterance": False,
            },
        }
    )
    runtime = ScrephVoiceSessionRuntime.__new__(ScrephVoiceSessionRuntime)
    runtime.settings_adapter = SimpleNamespace(
        capture_snapshot=lambda: snapshot
    )
    runtime.service = _RequestCaptureService()
    runtime._track_usage = lambda handle: handle

    runtime.start_session(consumer_request_id="request-1")

    assert runtime.service.request.provider_id == provider_id
    assert runtime.service.request.mode is expected_mode
    assert runtime.service.request.audio_format.sample_rate_hz == expected_rate
    if provider_id == "openai":
        assert runtime.service.request.provider_options == {
            "route": "openai",
            "api_key": "test-key",
            "model": "whisper-1",
            "provider_api_key": "",
            "api_base": "",
            "api_version": "",
            "custom_llm_provider": "",
            "max_retries": 0,
            "realtime_model": "gpt-live-transcribe",
            "delay": "low",
            "languages": ("ru", "en"),
            "prompt": "Техническая диктовка.",
            "keywords": ("Screph",),
            "final_review": "always",
            "final_review_model": "gpt-transcribe",
        }
