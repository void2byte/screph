"""OpenAI cleanup proofs with injected resources; no SDK, audio device or network."""
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.test_voice_cloud_provider_adapters import _callbacks, _request
from voice_control.session import AudioFormat, VoiceFailureCode, VoiceSessionMode, VoiceSessionState
from voice_control.session.adapters.openai import OpenAIProviderFactory


class CloseResource:
    def __init__(self, *, fail=False, mark_closed_before_failure=False):
        self.calls = 0
        self.closed = False
        self.fail = fail
        self.mark_closed_before_failure = mark_closed_before_failure
        self.failure = RuntimeError("synthetic native close failure")

    def close(self):
        self.calls += 1
        # Model SDKs which mark themselves closed before a transport raises;
        # the next call would return normally without retrying that transport.
        if self.closed:
            return
        if self.mark_closed_before_failure:
            self.closed = True
        if self.fail:
            raise self.failure
        self.closed = True


def live(**kwargs):
    return OpenAIProviderFactory(**kwargs).create(_request(
        "openai", VoiceSessionMode.LIVE, sample_rate=24_000,
        options={"api_key": "synthetic-key"},
    ))


@pytest.mark.parametrize("resource_name", ["socket", "audio"])
@pytest.mark.parametrize("before_failure", [False, True])
def test_native_close_failure_retains_exact_owner_and_cannot_become_noop_success(resource_name, before_failure):
    session = live()
    broken = CloseResource(fail=True, mark_closed_before_failure=before_failure)
    independent = CloseResource()
    session._ws = broken if resource_name == "socket" else independent
    session._review_audio = broken if resource_name == "audio" else independent
    callbacks = _callbacks([], [], [])
    session._callbacks = callbacks

    if resource_name == "socket":
        with pytest.raises(RuntimeError, match="cleanup is unconfirmed") as cancelled:
            session.request_cancel()
        assert cancelled.value.__cause__ is broken.failure
    for _ in range(2):
        with pytest.raises(ExceptionGroup, match="cleanup is incomplete"):
            session.close()
        assert not session._closed and session._callbacks is callbacks
    assert (session._ws if resource_name == "socket" else session._review_audio) is broken
    assert broken.calls == 1 and independent.calls == 1
    with pytest.raises(RuntimeError, match="session is closing"):
        session.start(callbacks)


@pytest.mark.parametrize("before_failure", [False, True])
def test_batch_client_unknown_close_is_sticky_even_when_sdk_reports_closed(before_failure):
    client = CloseResource(fail=True, mark_closed_before_failure=before_failure)
    session = OpenAIProviderFactory(client_builder=lambda _key: client).create(_request(
        "openai", VoiceSessionMode.BATCH, options={"api_key": "synthetic-key"},
    ))
    callbacks = _callbacks([], [], [])
    session.start(callbacks)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="cleanup is unconfirmed") as failed:
            session.close()
        assert failed.value.__cause__ is client.failure
    assert session._client is client and session._callbacks is callbacks
    assert not session._closed and client.calls == 1
    with pytest.raises(RuntimeError, match="session is closing"):
        session.finish_input(captured_audio=b"", audio_format=AudioFormat())


def test_final_review_client_remains_owned_and_cleanup_failure_propagates():
    client = CloseResource(fail=True, mark_closed_before_failure=True)
    transcribe = Mock(return_value=SimpleNamespace(text="reviewed"))
    client.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=transcribe))
    builder = Mock(return_value=client)
    session = live(client_builder=builder)
    session._review_audio = io.BytesIO(b"\0\0")
    socket = session._ws = CloseResource()

    with pytest.raises(RuntimeError, match="cleanup is unconfirmed"):
        session._run_final_review(AudioFormat(sample_rate_hz=24_000))
    assert session._review_client is client and not session._closed
    for _ in range(2):
        with pytest.raises(ExceptionGroup):
            session.close()
    assert client.calls == 1 and socket.calls == 1
    assert session._review_audio.closed
    builder.assert_called_once()
    transcribe.assert_called_once()


def test_worker_timeout_retains_audio_and_successful_stages_until_same_worker_stops():
    session = live()
    socket, audio = CloseResource(), CloseResource()
    session._ws, session._review_audio = socket, audio
    worker = SimpleNamespace(is_alive=Mock(return_value=True), join=Mock())
    session._receiver = worker
    with pytest.raises(ExceptionGroup, match="cleanup is incomplete"):
        session.close()
    assert not session._closed and not audio.closed
    assert session._receiver is worker and socket.calls == 1
    worker.is_alive.return_value = False
    session.close()
    session.close()
    assert session._closed and socket.calls == 1 and audio.calls == 1


def test_cancel_and_close_share_one_native_close_receipt():
    session = live()
    entered, release = threading.Event(), threading.Event()
    socket = CloseResource()
    original_close = socket.close

    def close():
        entered.set()
        assert release.wait(2)
        original_close()

    socket.close = close
    session._ws = socket
    with ThreadPoolExecutor(max_workers=2) as executor:
        cancel = executor.submit(session.request_cancel)
        assert entered.wait(2)
        closed = executor.submit(session.close)
        release.set()
        cancel.result(timeout=2)
        closed.result(timeout=2)
    assert session._closed and socket.calls == 1


def test_real_service_keeps_microphone_lease_after_unconfirmed_openai_client_close():
    from tests.test_voice_session_service import _service, _request as service_request, _wait_for

    client = CloseResource(fail=True, mark_closed_before_failure=True)
    session = OpenAIProviderFactory(client_builder=lambda _key: client).create(_request(
        "openai", VoiceSessionMode.BATCH, options={"api_key": "synthetic-key"},
    ))
    service, _captures = _service(session)
    handle = service.start_session(service_request())
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    assert handle.cancel()
    terminal = handle.wait_terminal(timeout=2)
    assert terminal.failure.code is VoiceFailureCode.RESOURCE_CLEANUP_FAILED
    assert service.microphone_owner_session_id == handle.session_id
    blocked = service.start_session(service_request()).wait_terminal(timeout=1)
    assert blocked.failure.code is VoiceFailureCode.MICROPHONE_BUSY
    with pytest.raises(ExceptionGroup, match="cleanup is incomplete"):
        service.close(timeout=0.1)
    assert service.microphone_owner_session_id == handle.session_id
    assert client.calls == 1 and not session._closed


def test_interrupted_sdk_close_retains_first_failure_and_cannot_become_noop_receipt():
    client = CloseResource(mark_closed_before_failure=True)
    interrupted = KeyboardInterrupt("synthetic interruption after SDK flag flipped")

    def close():
        client.calls += 1
        if client.closed:
            return
        client.closed = True
        raise interrupted

    client.close = close
    session = OpenAIProviderFactory(client_builder=lambda _key: client).create(_request(
        "openai", VoiceSessionMode.BATCH, options={"api_key": "synthetic-key"},
    ))
    with pytest.raises(KeyboardInterrupt) as first:
        session.close()
    assert first.value is interrupted
    with pytest.raises(RuntimeError, match="cleanup is unconfirmed") as retried:
        session.close()
    assert retried.value.__cause__ is interrupted
    assert session._client is client and not session._closed and client.calls == 1
