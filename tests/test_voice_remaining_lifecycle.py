"""Portable teardown proofs with synthetic providers and transports only."""

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.test_voice_session_service import (
    FakeCaptureFactory, FakeProvider, FakeProviderFactory, _request, _wait_for,
)
from tests.test_voice_cloud_provider_adapters import (
    _GoogleSpeech, _callbacks, _request as provider_request,
)
from voice_control.session import AudioFormat, VoiceSessionMode, VoiceSessionService, VoiceSessionState
from voice_control.session.adapters.google import GoogleProviderFactory
from voice_control.session.adapters.yandex import YandexProviderFactory, _YandexRuntime


def test_service_timeout_preserves_executor_factories_and_queued_cleanup():
    entered, release = threading.Event(), threading.Event()

    class BlockedProvider(FakeProvider):
        def start(self, callbacks):
            entered.set()
            assert release.wait(2)
            super().start(callbacks)

    provider = BlockedProvider()
    capture_factory = FakeCaptureFactory()
    provider_factory = FakeProviderFactory(provider)
    capture_factory.close = Mock()
    provider_factory.close = Mock()
    service = VoiceSessionService(capture_factory=capture_factory, provider_factories=[provider_factory])
    handle = service.start_session(_request())
    assert entered.wait(1)
    try:
        with pytest.raises(RuntimeError, match="still active"):
            service.close(timeout=.01)
        assert service.active_session_id == handle.session_id
        assert service.microphone_owner_session_id == handle.session_id
        capture_factory.close.assert_not_called()
        provider_factory.close.assert_not_called()
        assert not service._executor._shutdown
    finally:
        release.set()
        assert handle.wait_terminal(2) is not None
        service.close()
    assert service.active_session_id is None
    assert provider.closed


def test_service_reports_retained_cleanup_and_retries_only_failed_factory_stages():
    provider = FakeProvider()
    capture_factory = FakeCaptureFactory()
    provider_factory = FakeProviderFactory(provider)
    capture_factory.close = Mock()
    provider_factory.close = Mock(side_effect=[RuntimeError("factory pending"), None])
    service = VoiceSessionService(capture_factory=capture_factory, provider_factories=[provider_factory])
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    capture = capture_factory.sessions[0]
    capture.close_error = RuntimeError("capture pending")
    handle.cancel()
    assert handle.wait_terminal(2) is not None
    try:
        with pytest.raises(ExceptionGroup, match="cleanup is incomplete"):
            service.close(timeout=.01)
        assert service.microphone_owner_session_id == handle.session_id
        capture_factory.close.assert_not_called()
    finally:
        capture.close_error = None
    with pytest.raises(RuntimeError, match="factory pending"):
        service.close()
    service.close()
    service.close()
    assert capture_factory.close.call_count == 1
    assert provider_factory.close.call_count == 2


def google_batch(tmp_path, client):
    credentials = tmp_path / "credentials.json"
    credentials.write_text("{}", encoding="utf-8")
    return GoogleProviderFactory(client_builder=lambda _: (client, _GoogleSpeech)).create(provider_request(
        "google", VoiceSessionMode.BATCH, options={"google_credentials_path": str(credentials)},
    ))


def test_google_batch_deadline_disables_retry_and_cancel_suppresses_late_result(tmp_path):
    entered, release = threading.Event(), threading.Event()
    kwargs_seen = {}

    def recognize(**kwargs):
        kwargs_seen.update(kwargs)
        entered.set()
        assert release.wait(2)
        return SimpleNamespace(results=[SimpleNamespace(alternatives=[SimpleNamespace(transcript="late")])])

    transport = SimpleNamespace(close=Mock())
    session = google_batch(tmp_path, SimpleNamespace(recognize=recognize, transport=transport))
    finals = []
    session.start(_callbacks([], finals, []))
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.finish_input, captured_audio=b"\x00\x00", audio_format=AudioFormat())
        assert entered.wait(1)
        session.request_cancel()
        release.set()
        assert future.result(2).text == ""
    assert kwargs_seen["timeout"] == 30.0
    assert kwargs_seen["retry"] is None
    assert finals == []
    session.close()


class UnknownClose:
    def __init__(self):
        self.calls = 0
        self.closed = False
        self.failure = RuntimeError("native close failed")

    def close(self):
        self.calls += 1
        if self.closed:
            return
        self.closed = True
        raise self.failure


def yandex_factory(channel, *, stub):
    runtime = _YandexRuntime(
        grpc=SimpleNamespace(secure_channel=lambda *args: channel, ssl_channel_credentials=lambda: object()),
        pb2=None,
        stub_module=SimpleNamespace(RecognizerStub=stub),
    )
    return YandexProviderFactory(runtime_loader=lambda: runtime)


@pytest.mark.parametrize("provider", ["google", "yandex"])
@pytest.mark.parametrize("mode", [VoiceSessionMode.BATCH, VoiceSessionMode.LIVE])
def test_transport_failure_retains_original_owner_and_cannot_become_noop_success(tmp_path, provider, mode):
    transport = UnknownClose()
    if provider == "google":
        credentials = tmp_path / "credentials.json"
        credentials.write_text("{}", encoding="utf-8")
        session = GoogleProviderFactory(client_builder=lambda _: (SimpleNamespace(transport=transport), _GoogleSpeech)).create(
            provider_request("google", mode, options={"google_credentials_path": str(credentials)})
        )
    else:
        session = yandex_factory(transport, stub=lambda channel: object()).create(
            provider_request("yandex", mode, options={"api_key": "synthetic"})
        )
    for _ in range(2):
        with pytest.raises(RuntimeError, match="cleanup is unconfirmed") as caught:
            session.close()
        assert caught.value.__cause__ is transport.failure
        assert not session._closed
    assert transport.calls == 1


def test_yandex_partial_construction_retains_unknown_channel_cleanup():
    channel = UnknownClose()
    factory = yandex_factory(channel, stub=Mock(side_effect=RuntimeError("stub failed")))
    with pytest.raises(ExceptionGroup, match="construction and channel cleanup failed"):
        factory.create(provider_request("yandex", VoiceSessionMode.BATCH, options={"api_key": "synthetic"}))
    for _ in range(2):
        with pytest.raises(RuntimeError, match="construction cleanup is unconfirmed") as caught:
            factory.close()
        assert caught.value.__cause__ is channel.failure
    assert factory._pending_channels[id(channel)][0] is channel
    assert channel.calls == 1


@pytest.mark.parametrize("provider", ["google", "yandex"])
def test_interrupted_transport_close_keeps_unknown_outcome(tmp_path, provider):
    transport = UnknownClose()
    transport.failure = KeyboardInterrupt("synthetic interrupted close")
    if provider == "google":
        session = google_batch(tmp_path, SimpleNamespace(transport=transport))
    else:
        session = yandex_factory(transport, stub=lambda channel: object()).create(
            provider_request("yandex", VoiceSessionMode.BATCH, options={"api_key": "synthetic"})
        )
    with pytest.raises(KeyboardInterrupt):
        session.close()
    with pytest.raises(RuntimeError, match="cleanup is unconfirmed") as caught:
        session.close()
    assert caught.value.__cause__ is transport.failure
    assert not session._closed
    assert transport.calls == 1


def test_yandex_session_constructor_failure_closes_adopted_channel_once(monkeypatch):
    import voice_control.session.adapters.yandex as yandex

    channel = SimpleNamespace(close=Mock())
    factory = yandex_factory(channel, stub=lambda channel: object())
    monkeypatch.setattr(yandex, "_YandexBatchSession", Mock(side_effect=RuntimeError("session failed")))
    with pytest.raises(RuntimeError, match="session failed"):
        factory.create(provider_request("yandex", VoiceSessionMode.BATCH, options={"api_key": "synthetic"}))
    factory.close()
    channel.close.assert_called_once()
    assert not factory._pending_channels


def test_yandex_close_during_channel_construction_retains_inflight_owner():
    entered, release = threading.Event(), threading.Event()
    channel = SimpleNamespace(close=Mock())

    def create_channel(*args):
        entered.set()
        assert release.wait(2)
        return channel

    runtime = _YandexRuntime(
        grpc=SimpleNamespace(secure_channel=create_channel, ssl_channel_credentials=lambda: object()),
        pb2=None,
        stub_module=SimpleNamespace(RecognizerStub=Mock()),
    )
    factory = YandexProviderFactory(runtime_loader=lambda: runtime)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(factory.create, provider_request(
            "yandex", VoiceSessionMode.BATCH, options={"api_key": "synthetic"},
        ))
        assert entered.wait(1)
        try:
            with pytest.raises(RuntimeError, match="construction is in progress"):
                factory.close()
            assert factory._creating
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="closed during construction"):
            future.result(2)
    channel.close.assert_called_once()
    runtime.stub_module.RecognizerStub.assert_not_called()
    factory.close()


def test_yandex_unknown_construction_cleanup_blocks_replacement():
    channel = UnknownClose()
    stub = Mock(side_effect=RuntimeError("stub failed"))
    factory = yandex_factory(channel, stub=stub)
    request = provider_request("yandex", VoiceSessionMode.BATCH, options={"api_key": "synthetic"})
    with pytest.raises(ExceptionGroup):
        factory.create(request)
    with pytest.raises(RuntimeError, match="construction cleanup is pending"):
        factory.create(request)
    stub.assert_called_once()
    assert factory._pending_channels[id(channel)][0] is channel
    with pytest.raises(RuntimeError, match="cleanup is unconfirmed"):
        factory.close()
    assert channel.calls == 1


def test_google_cancel_during_spool_read_prevents_rpc(tmp_path):
    client = SimpleNamespace(recognize=Mock(), transport=SimpleNamespace(close=Mock()))
    session = google_batch(tmp_path, client)

    class Audio:
        def seek(self, _offset):
            pass

        def read(self):
            session.request_cancel()
            return b"\x00\x00"

    assert session.finish_input(captured_audio=Audio(), audio_format=AudioFormat()).text == ""
    client.recognize.assert_not_called()
    session.close()
