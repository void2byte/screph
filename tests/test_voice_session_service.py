from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from voice_control.session import (
    AudioFormat,
    AudioLevel,
    PartialTranscript,
    RecognitionFinal,
    SegmentFinal,
    SessionReady,
    SessionStateChanged,
    SessionTerminal,
    VOSK_CAPABILITY_DESCRIPTORS,
    VoiceFailureCode,
    VoiceSessionMode,
    VoiceSessionRequest,
    VoiceSessionState,
    VoiceTerminalStatus,
)
from voice_control.session.adapters.pyaudio_capture import PyAudioCaptureFactory
from voice_control.session.adapters.vosk import VoskProviderFactory
from voice_control.session.ports import ProviderCallbacks, ProviderFinalResult
from voice_control.session.service import VoiceSessionService


def _wait_for(predicate, *, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before timeout")


def _make_vosk_model_dir(path):
    for relative_path in (
        "am/final.mdl",
        "conf/mfcc.conf",
        "conf/model.conf",
        "graph/phones/word_boundary.int",
        "graph/HCLG.fst",
    ):
        target = path / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fixture")
    return path


def test_vosk_provider_reports_missing_model_without_raw_os_error(tmp_path):
    missing_model = tmp_path / "missing-vosk-model"

    try:
        VoskProviderFactory().create(
            VoiceSessionRequest(
                consumer_request_id="missing-model",
                provider_id="vosk",
                mode=VoiceSessionMode.BATCH,
                provider_options={"model_path": str(missing_model)},
            )
        )
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("missing Vosk model was accepted")

    assert message == (
        f"Configured Vosk model directory is missing: "
        f"{missing_model.resolve()}"
    )
    assert "WinError" not in message


class FakeCapture:
    def __init__(self, *, start_error: Exception | None = None) -> None:
        self.start_error = start_error
        self.close_error: Exception | None = None
        self.on_audio = None
        self.on_error = None
        self.started = False
        self.stopped = False
        self.paused = False
        self.pause_calls = 0
        self.resume_calls = 0
        self.cancelled = False
        self.closed = False

    def start(self, on_audio, on_error) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.on_audio = on_audio
        self.on_error = on_error
        self.started = True

    def emit(self, payload: bytes) -> None:
        assert self.on_audio is not None
        self.on_audio(payload)

    def fail(self, message: str) -> None:
        assert self.on_error is not None
        self.on_error(message)

    def stop(self) -> None:
        self.stopped = True

    def pause(self) -> bool:
        self.pause_calls += 1
        self.paused = True
        return True

    def resume(self) -> bool:
        self.resume_calls += 1
        self.paused = False
        return True

    def cancel(self) -> None:
        self.cancelled = True

    def close(self) -> None:
        if self.close_error is not None:
            raise self.close_error
        self.closed = True


class FakeCaptureFactory:
    def __init__(self) -> None:
        self.sessions: list[FakeCapture] = []
        self.next_start_error: Exception | None = None

    def create(self, *, session_id, audio_format, device_id):
        del session_id, audio_format, device_id
        session = FakeCapture(start_error=self.next_start_error)
        self.next_start_error = None
        self.sessions.append(session)
        return session

    def close(self):
        return None


class CollectingDiagnosticSink:
    def __init__(self) -> None:
        self.notices = []

    def emit(self, notice) -> None:
        self.notices.append(notice)


class FakeProvider:
    def __init__(
        self,
        *,
        final_text: str = "recognized",
        start_gate: threading.Event | None = None,
        start_error: Exception | None = None,
    ) -> None:
        self.final_text = final_text
        self.start_gate = start_gate
        self.start_error = start_error
        self.callbacks: ProviderCallbacks | None = None
        self.received = []
        self.captured_audio: bytes | None = None
        self.captured_audio_was_spooled = False
        self.started = False
        self.finished = False
        self.cancelled = False
        self.closed = False

    def start(self, callbacks: ProviderCallbacks) -> None:
        self.callbacks = callbacks
        if self.start_gate is not None:
            assert self.start_gate.wait(timeout=2.0)
        if self.start_error is not None:
            raise self.start_error
        self.started = True

    def submit_audio(self, frame) -> None:
        self.received.append(frame)
        assert self.callbacks is not None
        self.callbacks.on_partial("partial")

    def finish_input(self, *, captured_audio, audio_format):
        del audio_format
        self.captured_audio_was_spooled = bool(
            getattr(captured_audio, "_rolled", False)
        )
        if captured_audio is None:
            self.captured_audio = None
        else:
            read = getattr(captured_audio, "read", None)
            if callable(read):
                captured_audio.seek(0)
                self.captured_audio = bytes(read())
            else:
                self.captured_audio = bytes(captured_audio)
        self.finished = True
        return ProviderFinalResult(text=self.final_text)

    def cancel(self) -> None:
        self.cancelled = True

    def close(self) -> None:
        self.closed = True


class FailingDuringFinishProvider(FakeProvider):
    def finish_input(self, *, captured_audio, audio_format):
        del captured_audio, audio_format
        assert self.callbacks is not None
        self.callbacks.on_error("provider failed while draining")
        return ProviderFinalResult(text="must not be committed")


class BlockingFinishProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__(final_text="")
        self.finish_entered = threading.Event()
        self.finish_release = threading.Event()
        self.cancel_requested = threading.Event()

    def finish_input(self, *, captured_audio, audio_format):
        del captured_audio, audio_format
        self.finish_entered.set()
        assert self.finish_release.wait(timeout=2.0)
        return ProviderFinalResult(
            text="" if self.cancel_requested.is_set() else "must not commit"
        )

    def request_cancel(self) -> None:
        self.cancel_requested.set()

    def cancel(self) -> None:
        self.cancel_requested.set()
        super().cancel()


@dataclass
class FakeProviderFactory:
    provider: FakeProvider
    provider_id: str = "fake"
    supports_error: Exception | None = None
    create_error: Exception | None = None

    def supports_mode(self, mode: VoiceSessionMode) -> bool:
        if self.supports_error is not None:
            raise self.supports_error
        return mode in {VoiceSessionMode.BATCH, VoiceSessionMode.LIVE}

    def create(self, request):
        del request
        if self.create_error is not None:
            raise self.create_error
        return self.provider

    def close(self):
        return None


def _request(
    *,
    mode: VoiceSessionMode = VoiceSessionMode.BATCH,
    max_audio_bytes: int = 1024,
) -> VoiceSessionRequest:
    return VoiceSessionRequest(
        consumer_request_id="consumer-1",
        provider_id="fake",
        mode=mode,
        max_audio_bytes=max_audio_bytes,
    )


def _service(
    provider: FakeProvider,
    *,
    diagnostic_sink=None,
    **service_options,
):
    capture_factory = FakeCaptureFactory()
    service = VoiceSessionService(
        capture_factory=capture_factory,
        provider_factories=[FakeProviderFactory(provider)],
        diagnostic_sink=diagnostic_sink,
        **service_options,
    )
    return service, capture_factory


class _InlineRejectingExecutor:
    def __init__(self) -> None:
        self.reject_submissions = False

    def submit(self, callback, *args):
        if self.reject_submissions:
            raise RuntimeError("executor rejected task")
        callback(*args)
        return SimpleNamespace()


def test_voice_session_request_recursively_freezes_provider_options():
    options = {
        "model": {"path": "model-a"},
        "hints": ["one"],
        "payload": bytearray(b"ab"),
    }
    request = VoiceSessionRequest(
        consumer_request_id="immutable-request",
        provider_id="fake",
        mode=VoiceSessionMode.LIVE,
        provider_options=options,
    )

    options["model"]["path"] = "model-b"
    options["hints"].append("two")
    options["payload"][0] = ord("z")

    assert request.provider_options["model"]["path"] == "model-a"
    assert request.provider_options["hints"] == ("one",)
    assert request.provider_options["payload"] == b"ab"

    try:
        request.provider_options["model"]["path"] = "model-c"
    except TypeError:
        pass
    else:
        raise AssertionError("nested provider options must be immutable")


def test_executor_rejection_still_releases_active_voice_session():
    for action, expected_status in (
        ("finish_input", VoiceTerminalStatus.FAILED),
        ("cancel", VoiceTerminalStatus.CANCELLED),
    ):
        provider = FakeProvider()
        capture_factory = FakeCaptureFactory()
        executor = _InlineRejectingExecutor()
        service = VoiceSessionService(
            capture_factory=capture_factory,
            provider_factories=[FakeProviderFactory(provider)],
            executor=executor,
        )
        handle = service.start_session(_request())
        assert handle.state is VoiceSessionState.LISTENING

        executor.reject_submissions = True
        assert getattr(handle, action)() is True
        terminal = handle.wait_terminal(timeout=0.1)

        assert terminal is not None
        assert terminal.status is expected_status
        if action == "finish_input":
            assert terminal.failure is not None
            assert terminal.failure.code is VoiceFailureCode.INTERNAL_ERROR
        assert capture_factory.sessions[0].closed is True
        assert provider.closed is True
        assert service.active_session_id is None
        assert service.microphone_owner_session_id is None
        service.close()


def test_provider_capability_failure_returns_terminal_and_releases_mic():
    provider = FakeProvider()
    service = VoiceSessionService(
        capture_factory=FakeCaptureFactory(),
        provider_factories=[
            FakeProviderFactory(
                provider,
                supports_error=RuntimeError("capability probe failed"),
            )
        ],
    )

    handle = service.start_session(_request())
    terminal = handle.wait_terminal(timeout=0.1)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.FAILED
    assert terminal.failure is not None
    assert terminal.failure.code is VoiceFailureCode.PROVIDER_UNAVAILABLE
    assert service.active_session_id is None
    assert service.microphone_owner_session_id is None
    service.close()


def test_provider_creation_failure_is_reported_as_unavailable_and_retryable():
    provider = FakeProvider()
    service = VoiceSessionService(
        capture_factory=FakeCaptureFactory(),
        provider_factories=[
            FakeProviderFactory(
                provider,
                create_error=FileNotFoundError("configured model is missing"),
            )
        ],
    )

    handle = service.start_session(_request())
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.FAILED
    assert terminal.failure is not None
    assert terminal.failure.code is VoiceFailureCode.PROVIDER_UNAVAILABLE
    assert terminal.failure.retryable is True
    assert service.active_session_id is None
    assert service.microphone_owner_session_id is None
    service.close()


def test_vosk_capability_descriptors_do_not_load_the_provider_sdk(monkeypatch):
    def unexpected_provider_import(name):
        raise AssertionError(f"descriptor inspection imported {name}")

    monkeypatch.setattr(
        "voice_control.session.adapters.vosk.importlib.import_module",
        unexpected_provider_import,
    )
    factory = VoskProviderFactory()

    assert factory.capability_descriptors is VOSK_CAPABILITY_DESCRIPTORS
    assert {
        descriptor.mode for descriptor in factory.capability_descriptors
    } == {VoiceSessionMode.BATCH, VoiceSessionMode.LIVE}
    assert all(
        descriptor.provider_id == factory.provider_id
        and descriptor.transport == "local"
        and descriptor.requires_model_asset
        and descriptor.sample_rate_configurable
        for descriptor in factory.capability_descriptors
    )
    assert factory.supports_mode(VoiceSessionMode.BATCH)
    assert factory.supports_mode(VoiceSessionMode.LIVE)


def test_batch_session_has_ready_final_terminal_and_releases_resources():
    provider = FakeProvider(final_text="hello")
    service, captures = _service(provider)

    handle = service.start_session(_request())
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    captures.sessions[0].emit(b"\x01\x00\x02\x00")

    assert handle.finish_input() is True
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.COMPLETED
    assert terminal.final_text == "hello"
    assert terminal.audio_seconds == pytest.approx(2 / 16_000)
    assert provider.captured_audio == b"\x01\x00\x02\x00"
    assert captures.sessions[0].stopped is True
    assert captures.sessions[0].closed is True
    assert provider.closed is True
    assert service.active_session_id is None
    assert service.microphone_owner_session_id is None

    events = handle.events
    assert any(isinstance(event, SessionReady) for event in events)
    assert any(isinstance(event, RecognitionFinal) for event in events)
    assert isinstance(events[-1], SessionTerminal)
    sequences = [event.metadata.sequence for event in events]
    assert sequences == sorted(sequences)
    assert len(sequences) == len(set(sequences))
    service.close()


def test_capture_publishes_normalized_audio_level_without_retaining_pcm():
    provider = FakeProvider(final_text="heard")
    service, captures = _service(provider)
    handle = service.start_session(_request())
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    delivered = []
    subscription = handle.subscribe(delivered.append, replay=False)

    captures.sessions[0].emit(
        b"\x00\x80\x00\xc0\x00\x00\x00\x40\xff\x7f"
    )

    levels = [event for event in delivered if isinstance(event, AudioLevel)]
    assert len(levels) == 1
    assert 0.0 < levels[0].rms <= levels[0].peak <= 1.0
    assert levels[0].peak == 1.0
    assert not hasattr(levels[0], "payload")
    assert levels[0].waveform == (
        -1.0,
        -0.5,
        0.0,
        0.5,
        32767 / 32768,
    )
    assert all(not isinstance(event, AudioLevel) for event in handle.events)

    subscription.cancel()
    handle.cancel()
    assert handle.wait_terminal(timeout=2.0) is not None
    service.close()


def test_batch_session_spools_long_audio_and_removes_terminal_file(tmp_path):
    provider = FakeProvider(final_text="spooled")
    service, captures = _service(
        provider,
        batch_spool_directory=tmp_path,
        batch_memory_limit_bytes=2,
    )
    handle = service.start_session(_request())
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

    captures.sessions[0].emit(b"\x01\x00\x02\x00")
    assert handle.finish_input() is True
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.COMPLETED
    assert provider.captured_audio == b"\x01\x00\x02\x00"
    assert provider.captured_audio_was_spooled is True
    assert tuple(tmp_path.iterdir()) == ()
    service.close()


def test_batch_session_cancel_removes_spooled_audio(tmp_path):
    provider = FakeProvider()
    service, captures = _service(
        provider,
        batch_spool_directory=tmp_path,
        batch_memory_limit_bytes=2,
    )
    handle = service.start_session(_request())
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

    captures.sessions[0].emit(b"\x01\x00\x02\x00")
    assert handle.cancel() is True
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.CANCELLED
    assert tuple(tmp_path.iterdir()) == ()
    service.close()


def test_live_session_streams_frames_and_ignores_callbacks_after_cancel():
    provider = FakeProvider(final_text="live final")
    diagnostics = CollectingDiagnosticSink()
    service, captures = _service(provider, diagnostic_sink=diagnostics)
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

    captures.sessions[0].emit(b"\x01\x00")
    _wait_for(
        lambda: any(isinstance(event, PartialTranscript) for event in handle.events)
    )
    assert len(provider.received) == 1

    assert handle.cancel() is True
    terminal = handle.wait_terminal(timeout=2.0)
    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.CANCELLED
    event_count = len(handle.events)

    assert provider.callbacks is not None
    provider.callbacks.on_partial("late callback")
    provider.callbacks.on_partial("another late callback")
    captures.sessions[0].emit(b"\x02\x00")
    captures.sessions[0].emit(b"\x03\x00")
    assert len(handle.events) == event_count
    assert {
        (notice.code, notice.phase) for notice in diagnostics.notices
    } == {
        ("stale_callback_ignored", "audio"),
        ("stale_callback_ignored", "partial"),
    }
    assert all(
        not hasattr(notice, "text")
        and "late callback" not in repr(notice)
        for notice in diagnostics.notices
    )
    assert provider.cancelled is True
    assert captures.sessions[0].cancelled is True
    service.close()


def test_live_session_pause_discards_audio_until_the_same_session_resumes():
    provider = FakeProvider(final_text="live final")
    service, captures = _service(provider)
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    capture = captures.sessions[0]

    capture.emit(b"\x01\x00")
    assert len(provider.received) == 1

    assert handle.pause_input() is True
    assert handle.is_paused is True
    assert capture.paused is True
    capture.emit(b"\x02\x00")
    assert len(provider.received) == 1

    assert handle.resume_input() is True
    assert handle.is_paused is False
    assert capture.paused is False
    capture.emit(b"\x03\x00")
    assert [frame.payload for frame in provider.received] == [
        b"\x01\x00",
        b"\x03\x00",
    ]
    assert capture.pause_calls == 1
    assert capture.resume_calls == 1

    assert handle.finish_input() is True
    assert handle.wait_terminal(timeout=2.0) is not None
    assert handle.is_paused is False
    service.close()


def test_pause_is_rejected_when_session_ends_during_capture_pause():
    service, captures = _service(FakeProvider())
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: any(isinstance(e, SessionReady) for e in handle.events))

    def pause_after_cancel() -> bool:
        assert handle.cancel() is True
        assert handle.wait_terminal(timeout=2.0) is not None
        return True

    captures.sessions[0].pause = pause_after_cancel

    assert handle.pause_input() is False
    assert handle.state is VoiceSessionState.CANCELLED
    assert handle.is_paused is False
    service.close()


def test_live_transcript_revision_keeps_finalized_prefix_visible():
    provider = FakeProvider(final_text="alpha beta")
    service, _captures = _service(provider)
    handle = service.start_session(
        VoiceSessionRequest(
            consumer_request_id="merge-contract",
            provider_id="fake",
            mode=VoiceSessionMode.LIVE,
            partial_event_min_interval_seconds=0,
        )
    )
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    assert provider.callbacks is not None

    provider.callbacks.on_partial("alpha")
    provider.callbacks.on_segment_final("alpha")
    provider.callbacks.on_partial("beta")

    updates = [
        event
        for event in handle.events
        if isinstance(event, (PartialTranscript, SegmentFinal))
    ]
    assert [event.snapshot.text for event in updates] == [
        "alpha",
        "alpha",
        "alpha beta",
    ]
    assert [event.snapshot.revision for event in updates] == [1, 2, 3]
    assert updates[0].snapshot.segment_id == updates[1].snapshot.segment_id
    assert updates[2].snapshot.segment_id != updates[1].snapshot.segment_id
    assert updates[2].snapshot.stable_prefix == "alpha"
    assert updates[2].snapshot.unstable_suffix == "beta"

    provider.callbacks.on_segment_final("beta")
    assert handle.finish_input() is True
    terminal = handle.wait_terminal(timeout=2.0)
    assert terminal is not None
    assert terminal.final_text == "alpha beta"
    final = next(
        event for event in handle.events if isinstance(event, RecognitionFinal)
    )
    assert final.snapshot.text == "alpha beta"
    assert final.snapshot.revision == 5
    service.close()


def test_live_finish_uses_the_same_completed_terminal_contract():
    provider = FakeProvider(final_text="live final")
    service, captures = _service(provider)
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    captures.sessions[0].emit(b"\x01\x00")

    assert handle.finish_input() is True
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.COMPLETED
    assert terminal.final_text == "live final"
    assert provider.captured_audio is None
    assert captures.sessions[0].closed is True
    assert provider.closed is True
    service.close()


def test_cancel_during_draining_wins_over_completed_empty_terminal():
    provider = BlockingFinishProvider()
    service, _captures = _service(provider)
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

    assert handle.finish_input() is True
    assert provider.finish_entered.wait(timeout=2.0)
    assert handle.cancel() is True
    provider.finish_release.set()
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.CANCELLED
    assert terminal.final_text == ""
    assert not any(
        isinstance(event, RecognitionFinal) for event in handle.events
    )
    assert provider.cancelled is True
    assert service.active_session_id is None
    service.close()


def test_second_session_is_rejected_while_microphone_is_leased():
    provider = FakeProvider()
    service, _captures = _service(provider)
    first = service.start_session(_request())
    _wait_for(lambda: first.state is VoiceSessionState.LISTENING)

    second = service.start_session(
        VoiceSessionRequest(
            consumer_request_id="consumer-2",
            provider_id="fake",
            mode=VoiceSessionMode.BATCH,
        )
    )
    terminal = second.wait_terminal(timeout=1.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.FAILED
    assert terminal.failure is not None
    assert terminal.failure.code is VoiceFailureCode.MICROPHONE_BUSY
    assert service.active_session_id == first.session_id
    first.cancel()
    assert first.wait_terminal(timeout=2.0) is not None
    service.close()


def test_service_close_cancels_active_session_and_releases_resources():
    provider = FakeProvider()
    service, captures = _service(provider)
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

    service.close()

    terminal = handle.wait_terminal(timeout=0.1)
    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.CANCELLED
    assert captures.sessions[0].cancelled is True
    assert captures.sessions[0].closed is True
    assert provider.cancelled is True
    assert provider.closed is True
    assert service.active_session_id is None
    assert service.microphone_owner_session_id is None


def test_cleanup_failure_keeps_microphone_quarantined_until_close_retry():
    provider = FakeProvider()
    service, captures = _service(provider)
    handle = service.start_session(_request(mode=VoiceSessionMode.LIVE))
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
    capture = captures.sessions[0]
    capture.close_error = RuntimeError("device close failed")

    assert handle.cancel() is True
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.FAILED
    assert terminal.failure is not None
    assert terminal.failure.code is VoiceFailureCode.RESOURCE_CLEANUP_FAILED
    assert service.active_session_id == handle.session_id
    assert service.microphone_owner_session_id == handle.session_id
    blocked = service.start_session(_request())
    blocked_terminal = blocked.wait_terminal(timeout=0.1)
    assert blocked_terminal is not None
    assert blocked_terminal.failure is not None
    assert blocked_terminal.failure.code is VoiceFailureCode.MICROPHONE_BUSY

    capture.close_error = None
    service.close(timeout=0.1)

    assert capture.closed is True
    assert service.active_session_id is None
    assert service.microphone_owner_session_id is None


def test_finish_requested_while_provider_starts_is_applied_after_ready():
    start_gate = threading.Event()
    provider = FakeProvider(final_text="deferred", start_gate=start_gate)
    service, _captures = _service(provider)
    handle = service.start_session(_request())
    _wait_for(lambda: handle.state is VoiceSessionState.STARTING)

    assert handle.finish_input() is True
    start_gate.set()
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.COMPLETED
    assert terminal.final_text == "deferred"
    assert provider.finished is True
    service.close()


def test_listening_callback_cannot_overtake_or_publish_ready_after_terminal_action():
    for action, expected_status in (
        ("finish_input", VoiceTerminalStatus.COMPLETED),
        ("cancel", VoiceTerminalStatus.CANCELLED),
    ):
        start_gate = threading.Event()
        provider = FakeProvider(final_text="ordered", start_gate=start_gate)
        service, _captures = _service(provider)
        handle = service.start_session(_request())
        observed = []

        def react_to_listening(event):
            observed.append(event)
            if (
                isinstance(event, SessionStateChanged)
                and event.state is VoiceSessionState.LISTENING
            ):
                assert getattr(handle, action)() is True

        subscription = handle.subscribe(react_to_listening)
        start_gate.set()
        terminal = handle.wait_terminal(timeout=2.0)

        assert terminal is not None
        assert terminal.status is expected_status
        ready_indexes = [
            index
            for index, event in enumerate(observed)
            if isinstance(event, SessionReady)
        ]
        if action == "finish_input":
            finishing_index = next(
                index
                for index, event in enumerate(observed)
                if (
                    isinstance(event, SessionStateChanged)
                    and event.state is VoiceSessionState.FINISHING
                )
            )
            assert ready_indexes and ready_indexes[0] < finishing_index
        else:
            assert ready_indexes == []
        subscription.cancel()
        service.close()


def test_capture_start_failure_rolls_back_provider_and_microphone():
    provider = FakeProvider()
    service, captures = _service(provider)
    captures.next_start_error = RuntimeError("device denied")

    handle = service.start_session(_request())
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.FAILED
    assert terminal.failure is not None
    assert terminal.failure.code is VoiceFailureCode.CAPTURE_START_FAILED
    assert provider.cancelled is True
    assert provider.closed is True
    assert service.active_session_id is None
    assert service.microphone_owner_session_id is None
    service.close()


def test_audio_limit_fails_batch_and_live_without_returning_partial_result():
    for mode in (VoiceSessionMode.BATCH, VoiceSessionMode.LIVE):
        provider = FakeProvider()
        service, captures = _service(provider)
        handle = service.start_session(
            _request(mode=mode, max_audio_bytes=2)
        )
        _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

        captures.sessions[0].emit(b"\x01\x00\x02\x00")
        terminal = handle.wait_terminal(timeout=2.0)

        assert terminal is not None
        assert terminal.status is VoiceTerminalStatus.FAILED
        assert terminal.failure is not None
        assert terminal.failure.code is VoiceFailureCode.AUDIO_BUFFER_LIMIT
        assert not any(
            isinstance(event, RecognitionFinal) for event in handle.events
        )
        assert provider.received == []
        service.close()


def test_audio_emitted_during_capture_start_is_not_lost():
    class _ImmediateCapture(FakeCapture):
        def start(self, on_audio, on_error) -> None:
            super().start(on_audio, on_error)
            on_audio(b"\x01\x00")

    class _ImmediateCaptureFactory(FakeCaptureFactory):
        def create(self, *, session_id, audio_format, device_id):
            del session_id, audio_format, device_id
            session = _ImmediateCapture()
            self.sessions.append(session)
            return session

    for mode in (VoiceSessionMode.BATCH, VoiceSessionMode.LIVE):
        provider = FakeProvider(final_text="early audio")
        capture_factory = _ImmediateCaptureFactory()
        service = VoiceSessionService(
            capture_factory=capture_factory,
            provider_factories=[FakeProviderFactory(provider)],
        )

        handle = service.start_session(_request(mode=mode))
        _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)
        assert handle.finish_input() is True
        terminal = handle.wait_terminal(timeout=2.0)

        assert terminal is not None
        assert terminal.status is VoiceTerminalStatus.COMPLETED
        if mode is VoiceSessionMode.BATCH:
            assert provider.captured_audio == b"\x01\x00"
        else:
            assert [frame.payload for frame in provider.received] == [
                b"\x01\x00"
            ]
        service.close()


def test_provider_failure_while_finishing_wins_over_completed_result():
    provider = FailingDuringFinishProvider()
    service, _captures = _service(provider)
    handle = service.start_session(_request())
    _wait_for(lambda: handle.state is VoiceSessionState.LISTENING)

    assert handle.finish_input() is True
    terminal = handle.wait_terminal(timeout=2.0)

    assert terminal is not None
    assert terminal.status is VoiceTerminalStatus.FAILED
    assert terminal.failure is not None
    assert terminal.failure.code is VoiceFailureCode.RECOGNITION_FAILED
    assert not any(isinstance(event, RecognitionFinal) for event in handle.events)
    service.close()


def test_pyaudio_adapter_uses_requested_device_and_format(monkeypatch):
    received: list[bytes] = []

    class FakeStream:
        def __init__(self, stream_callback) -> None:
            self.stream_callback = stream_callback
            self.active = False
            self.closed = False

        def start_stream(self):
            self.active = True
            assert self.stream_callback(b"\x01\x00", 1, None, 0) == (
                None,
                fake_module.paContinue,
            )

        def is_active(self):
            return self.active

        def stop_stream(self):
            self.active = False

        def close(self):
            self.closed = True

    class FakePyAudio:
        def __init__(self):
            self.open_kwargs = None
            self.stream = None
            self.terminated = False

        def get_device_info_by_index(self, index):
            assert index == 7
            return {"maxInputChannels": 1}

        def open(self, **kwargs):
            self.open_kwargs = kwargs
            self.stream = FakeStream(kwargs["stream_callback"])
            return self.stream

        def terminate(self):
            self.terminated = True

    instance = FakePyAudio()
    fake_module = SimpleNamespace(
        paInt16=8,
        paContinue=0,
        paComplete=1,
        paAbort=2,
        PyAudio=lambda: instance,
    )
    monkeypatch.setattr(
        "voice_control.session.adapters.pyaudio_capture.importlib.import_module",
        lambda name: fake_module if name == "pyaudio" else None,
    )
    factory = PyAudioCaptureFactory(chunk_frames=320)
    capture = factory.create(
        session_id="session-1",
        audio_format=AudioFormat(sample_rate_hz=16_000, channels=1),
        device_id="pyaudio:7",
    )

    capture.start(received.append, lambda error: (_ for _ in ()).throw(error))
    _wait_for(lambda: received == [b"\x01\x00"])
    assert capture.pause() is True
    assert instance.stream.active is False
    assert capture.resume() is True
    _wait_for(lambda: received == [b"\x01\x00", b"\x01\x00"])
    assert instance.stream.active is True
    capture.stop()
    capture.close()
    factory.close()

    assert {
        key: value
        for key, value in instance.open_kwargs.items()
        if key != "stream_callback"
    } == {
        "format": 8,
        "channels": 1,
        "rate": 16_000,
        "input": True,
        "frames_per_buffer": 320,
        "start": False,
        "input_device_index": 7,
    }
    assert callable(instance.open_kwargs["stream_callback"])
    assert instance.stream.closed is True
    assert instance.terminated is True


def test_pyaudio_failed_start_keeps_unclosed_stream_owned(monkeypatch):
    class BrokenStream:
        fail_close = True

        def start_stream(self):
            raise RuntimeError("capture start failed")

        def is_active(self):
            return False

        def close(self):
            if self.fail_close:
                raise RuntimeError("stream still open")

    stream = BrokenStream()
    terminated = []
    instance = SimpleNamespace(
        open=lambda **_kwargs: stream,
        terminate=lambda: terminated.append(True),
    )
    module = SimpleNamespace(paInt16=8, PyAudio=lambda: instance)
    monkeypatch.setattr(
        "voice_control.session.adapters.pyaudio_capture.importlib.import_module",
        lambda _name: module,
    )
    factory = PyAudioCaptureFactory()
    capture = factory.create(
        session_id="failed-start", audio_format=AudioFormat(), device_id=None
    )
    with pytest.raises(RuntimeError, match="capture start failed"):
        capture.start(lambda _audio: None, lambda _error: None)
    with pytest.raises(RuntimeError, match="active sessions"):
        factory.close()
    assert capture._stream is stream
    assert not terminated
    stream.fail_close = False
    capture.close()
    factory.close()
    assert terminated == [True]


def test_pyaudio_callback_failure_aborts_stream_and_reports_error(monkeypatch):
    reported_errors = []

    class CallbackStream:
        def __init__(self, stream_callback):
            self.stream_callback = stream_callback
            self.active = False
            self.callback_result = None

        def start_stream(self):
            self.active = True
            self.callback_result = self.stream_callback(
                b"\x01\x00",
                1,
                None,
                0,
            )

        def is_active(self):
            return self.active

        def stop_stream(self):
            self.active = False

        def close(self):
            pass

    class FakePyAudio:
        def __init__(self):
            self.stream = None

        def open(self, **kwargs):
            self.stream = CallbackStream(kwargs["stream_callback"])
            return self.stream

        def terminate(self):
            pass

    instance = FakePyAudio()
    fake_module = SimpleNamespace(
        paInt16=8,
        paContinue=0,
        paComplete=1,
        paAbort=2,
        PyAudio=lambda: instance,
    )
    monkeypatch.setattr(
        "voice_control.session.adapters.pyaudio_capture.importlib.import_module",
        lambda name: fake_module if name == "pyaudio" else None,
    )
    factory = PyAudioCaptureFactory()
    capture = factory.create(
        session_id="session-callback-error",
        audio_format=AudioFormat(),
        device_id=None,
    )
    capture.start(
        lambda _payload: (_ for _ in ()).throw(
            RuntimeError("consumer failed")
        ),
        reported_errors.append,
    )
    capture.close()
    factory.close()

    assert instance.stream.callback_result == (None, fake_module.paAbort)
    assert len(reported_errors) == 1
    assert str(reported_errors[0]) == "consumer failed"
    assert capture._closed is True


def test_vosk_batch_sessions_reuse_one_bounded_model_and_fresh_recognizers(
    monkeypatch, tmp_path
):
    model_path = _make_vosk_model_dir(tmp_path / "vosk-model")
    models = []
    recognizers = []

    class FakeModel:
        def __init__(self, path):
            self.path = path
            models.append(self)

    class FakeRecognizer:
        def __init__(self, model, sample_rate):
            self.model = model
            self.sample_rate = sample_rate
            self.chunks = []
            recognizers.append(self)

        def SetWords(self, enabled):
            assert enabled is True

        def AcceptWaveform(self, payload):
            self.chunks.append(payload)
            return False

        def Result(self):
            return '{"text": ""}'

        def FinalResult(self):
            return '{"text": "hello"}'

    fake_module = SimpleNamespace(
        Model=FakeModel,
        KaldiRecognizer=FakeRecognizer,
        SetLogLevel=lambda _level: None,
    )
    monkeypatch.setattr(
        "voice_control.session.adapters.vosk.importlib.import_module",
        lambda name: fake_module if name == "vosk" else None,
    )
    factory = VoskProviderFactory()
    request = VoiceSessionRequest(
        consumer_request_id="consumer",
        provider_id="vosk",
        mode=VoiceSessionMode.BATCH,
        provider_options={"model_path": str(model_path)},
    )

    for _ in range(2):
        provider = factory.create(request)
        provider.start(
            ProviderCallbacks(
                on_partial=lambda _text: None,
                on_stable=lambda _text: None,
                on_segment_final=lambda _text: None,
                on_error=lambda error: (_ for _ in ()).throw(error),
            )
        )
        result = provider.finish_input(
            captured_audio=b"\x01\x00",
            audio_format=request.audio_format,
        )
        provider.close()
        assert result.text == "hello"

    assert len(models) == 1
    assert len(recognizers) == 2
    assert recognizers[0] is not recognizers[1]

    next_model_path = _make_vosk_model_dir(tmp_path / "vosk-model-next")
    next_provider = factory.create(
        VoiceSessionRequest(
            consumer_request_id="consumer-next",
            provider_id="vosk",
            mode=VoiceSessionMode.BATCH,
            provider_options={"model_path": str(next_model_path)},
        )
    )
    next_provider.start(
        ProviderCallbacks(
            on_partial=lambda _text: None,
            on_stable=lambda _text: None,
            on_segment_final=lambda _text: None,
            on_error=lambda error: (_ for _ in ()).throw(error),
        )
    )
    next_provider.close()

    assert len(models) == 2
    assert tuple(factory._models) == (str(next_model_path.resolve()),)


def test_vosk_cancelled_model_loads_keep_one_bounded_loader_thread(
    monkeypatch, tmp_path
):
    release_model = threading.Event()

    class BlockingModel:
        def __init__(self, _path):
            assert release_model.wait(timeout=5.0)

    fake_module = SimpleNamespace(
        Model=BlockingModel,
        KaldiRecognizer=object,
        SetLogLevel=lambda _level: None,
    )
    monkeypatch.setattr(
        "voice_control.session.adapters.vosk.importlib.import_module",
        lambda name: fake_module if name == "vosk" else None,
    )

    class TrackingFactory(VoskProviderFactory):
        def __init__(self):
            super().__init__(model_load_close_timeout_seconds=0.05)
            self._calls_lock = threading.Lock()
            self._calls = 0

        @property
        def calls(self):
            with self._calls_lock:
                return self._calls

        def _get_model(self, model_path, cancel_requested):
            with self._calls_lock:
                self._calls += 1
            return super()._get_model(model_path, cancel_requested)

    factory = TrackingFactory()
    service = VoiceSessionService(
        capture_factory=FakeCaptureFactory(),
        provider_factories=[factory],
    )
    baseline_loaders = sum(
        thread.name == "VoskModelLoad" and thread.is_alive()
        for thread in threading.enumerate()
    )

    try:
        for index in range(4):
            model_path = _make_vosk_model_dir(
                tmp_path / f"vosk-model-{index}"
            )
            handle = service.start_session(
                VoiceSessionRequest(
                    consumer_request_id=f"consumer-{index}",
                    provider_id="vosk",
                    mode=VoiceSessionMode.BATCH,
                    provider_options={"model_path": str(model_path)},
                )
            )
            _wait_for(lambda: factory.calls >= index + 1)

            assert handle.cancel() is True
            terminal = handle.wait_terminal(timeout=2.0)
            assert terminal is not None
            assert terminal.status is VoiceTerminalStatus.CANCELLED
            assert service.active_session_id is None
            assert service.microphone_owner_session_id is None

        active_loaders = sum(
            thread.name == "VoskModelLoad" and thread.is_alive()
            for thread in threading.enumerate()
        )
        assert active_loaders == baseline_loaders + 1

        try:
            service.close()
        except RuntimeError as exc:
            assert "model loader did not stop cooperatively" in str(exc)
        else:
            raise AssertionError("service close accepted a live model loader")
    finally:
        release_model.set()
        service.close()
        _wait_for(
            lambda: sum(
                thread.name == "VoskModelLoad" and thread.is_alive()
                for thread in threading.enumerate()
            )
            <= baseline_loaders
        )


def test_vosk_close_quarantines_a_worker_that_is_still_alive(tmp_path):
    model_path = _make_vosk_model_dir(tmp_path / "vosk-model")
    provider = VoskProviderFactory().create(
        VoiceSessionRequest(
            consumer_request_id="consumer",
            provider_id="vosk",
            mode=VoiceSessionMode.LIVE,
            provider_options={"model_path": str(model_path)},
        )
    )
    release_worker = threading.Event()
    worker = threading.Thread(
        target=release_worker.wait,
        name="BlockedVoskWorker",
        daemon=True,
    )
    worker.start()
    provider._worker = worker
    provider._cancelled.set()

    try:
        try:
            provider.close()
        except RuntimeError as exc:
            assert "did not stop cooperatively" in str(exc)
        else:
            raise AssertionError("close accepted a live Vosk worker")

        assert provider._worker is worker
        assert worker.is_alive()
    finally:
        release_worker.set()
        worker.join(timeout=1.0)
        provider.close()

    assert provider._worker is None
