"""Yandex SpeechKit v3 provider adapter for batch and live sessions."""

from __future__ import annotations

import importlib
import queue
import threading
import uuid
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Iterator

from ..contracts import (
    AudioFrame,
    AudioFormat,
    VoiceCapabilityDescriptor,
    VoiceSessionMode,
    VoiceSessionRequest,
)
from ..ports import ProviderCallbacks, ProviderFinalResult


YANDEX_CAPABILITY_DESCRIPTORS = (
    VoiceCapabilityDescriptor(
        capability_id="voice.yandex.live",
        provider_id="yandex",
        mode=VoiceSessionMode.LIVE,
        transport="cloud",
        supports_interim=True,
        default_audio_format=AudioFormat(sample_rate_hz=16_000),
        sample_rate_configurable=True,
        requires_credentials=True,
        maturity="experimental",
    ),
    VoiceCapabilityDescriptor(
        capability_id="voice.yandex.batch",
        provider_id="yandex",
        mode=VoiceSessionMode.BATCH,
        transport="cloud",
        supports_interim=False,
        default_audio_format=AudioFormat(sample_rate_hz=16_000),
        sample_rate_configurable=True,
        requires_credentials=True,
        maturity="experimental",
    ),
)


@dataclass(frozen=True)
class _YandexRuntime:
    grpc: Any
    pb2: Any
    stub_module: Any


class YandexProviderFactory:
    provider_id = "yandex"
    capability_descriptors = YANDEX_CAPABILITY_DESCRIPTORS

    def __init__(
        self,
        *,
        runtime_loader: Callable[[], _YandexRuntime] | None = None,
        endpoint: str = "stt.api.cloud.yandex.net:443",
        close_timeout_seconds: float = 5.0,
    ) -> None:
        self._runtime_loader = runtime_loader or _load_yandex_runtime
        self._endpoint = str(endpoint)
        self._close_timeout_seconds = float(close_timeout_seconds)
        self._closed = False
        self._lock = threading.Lock()
        self._pending_channels: dict[int, tuple[Any, BaseException | None]] = {}
        self._creating = False
        self._cleaning = False

    def supports_mode(self, mode: VoiceSessionMode) -> bool:
        return mode in {VoiceSessionMode.BATCH, VoiceSessionMode.LIVE}

    def create(self, request: VoiceSessionRequest):
        with self._lock:
            if self._closed:
                raise RuntimeError("Yandex provider factory is closed")
            if self._creating or self._cleaning or self._pending_channels:
                raise RuntimeError("Yandex provider construction cleanup is pending")
            self._creating = True
        channel = None
        try:
            options = dict(request.provider_options)
            api_key = str(options.get("api_key") or "").strip()
            iam_token = str(options.get("iam_token") or "").strip()
            if not api_key and not iam_token:
                raise ValueError("Yandex API key or IAM token is required")
            if iam_token and not str(options.get("folder_id") or "").strip():
                raise ValueError("Yandex folder_id is required with an IAM token")
            runtime = self._runtime_loader()
            channel = runtime.grpc.secure_channel(
                self._endpoint,
                runtime.grpc.ssl_channel_credentials(),
            )
            with self._lock:
                self._pending_channels[id(channel)] = (channel, None)
                if self._closed:
                    raise RuntimeError("Yandex provider factory closed during construction")
            stub = runtime.stub_module.RecognizerStub(channel)
            session_type = (
                _YandexLiveSession
                if request.mode is VoiceSessionMode.LIVE
                else _YandexBatchSession
            )
            session = session_type(
                runtime=runtime,
                channel=channel,
                stub=stub,
                request=request,
                close_timeout_seconds=self._close_timeout_seconds,
            )
            with self._lock:
                if self._closed:
                    raise RuntimeError("Yandex provider factory closed during construction")
                self._pending_channels.pop(id(channel))
            return session
        except BaseException as construction_error:
            if channel is not None:
                try:
                    self._cleanup_channel(channel)
                except BaseException as cleanup_error:
                    raise BaseExceptionGroup(
                        "Yandex construction and channel cleanup failed",
                        [construction_error, cleanup_error],
                    )
            raise
        finally:
            with self._lock:
                self._creating = False

    def _cleanup_channel(self, channel) -> None:
        with self._lock:
            _, error = self._pending_channels[id(channel)]
        if error is not None:
            raise RuntimeError("Yandex channel construction cleanup is unconfirmed") from error
        try:
            channel.close()
        except BaseException as exc:
            with self._lock:
                self._pending_channels[id(channel)] = (channel, exc)
            raise
        else:
            with self._lock:
                self._pending_channels.pop(id(channel))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._creating or self._cleaning:
                raise RuntimeError("Yandex channel construction is in progress")
            pending = tuple(self._pending_channels.values())
            self._cleaning = True
        try:
            for channel, _error in pending:
                self._cleanup_channel(channel)
        finally:
            with self._lock:
                self._cleaning = False


class _YandexSessionBase:
    def __init__(
        self,
        *,
        runtime: _YandexRuntime,
        channel,
        stub,
        request: VoiceSessionRequest,
        close_timeout_seconds: float,
    ) -> None:
        self._runtime = runtime
        self._channel = channel
        self._stub = stub
        self._request = request
        self._close_timeout_seconds = close_timeout_seconds
        self._callbacks: ProviderCallbacks | None = None
        self._rpc = None
        self._closed = False
        self._cancelled = threading.Event()
        self._channel_close_error: BaseException | None = None

    def _close_channel(self) -> None:
        if self._channel_close_error is not None:
            raise RuntimeError("Yandex channel cleanup is unconfirmed") from self._channel_close_error
        try:
            self._channel.close()
        except BaseException as exc:
            self._channel_close_error = exc
            if not isinstance(exc, Exception):
                raise
            raise RuntimeError("Yandex channel cleanup is unconfirmed") from exc

    def _metadata(self) -> tuple[tuple[str, str], ...]:
        options = self._request.provider_options
        api_key = str(options.get("api_key") or "").strip()
        iam_token = str(options.get("iam_token") or "").strip()
        metadata = [
            (
                "authorization",
                f"Bearer {iam_token}" if iam_token else f"Api-Key {api_key}",
            ),
            (
                "x-client-request-id",
                str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        self._request.consumer_request_id,
                    )
                ),
            ),
        ]
        folder_id = str(options.get("folder_id") or "").strip()
        if folder_id:
            metadata.append(("x-folder-id", folder_id))
        return tuple(metadata)

    def _streaming_options(self, mode: VoiceSessionMode):
        pb2 = self._runtime.pb2
        processing_type = (
            pb2.RecognitionModelOptions.REAL_TIME
            if mode is VoiceSessionMode.LIVE
            else pb2.RecognitionModelOptions.FULL_DATA
        )
        return pb2.StreamingOptions(
            recognition_model=pb2.RecognitionModelOptions(
                audio_format=pb2.AudioFormatOptions(
                    raw_audio=pb2.RawAudio(
                        audio_encoding=pb2.RawAudio.LINEAR16_PCM,
                        sample_rate_hertz=(
                            self._request.audio_format.sample_rate_hz
                        ),
                        audio_channel_count=self._request.audio_format.channels,
                    )
                ),
                text_normalization=pb2.TextNormalizationOptions(
                    text_normalization=(
                        pb2.TextNormalizationOptions.TEXT_NORMALIZATION_ENABLED
                    ),
                    profanity_filter=False,
                    literature_text=True,
                ),
                language_restriction=pb2.LanguageRestrictionOptions(
                    restriction_type=(
                        pb2.LanguageRestrictionOptions.WHITELIST
                    ),
                    language_code=[self._request.language],
                ),
                audio_processing_type=processing_type,
                model=str(
                    self._request.provider_options.get("model") or "general"
                ),
            )
        )

    def _response_text(self, response) -> tuple[str, bool]:
        event_type = response.WhichOneof("Event")
        if event_type in {"partial", "final"}:
            event = getattr(response, event_type)
            alternatives = getattr(event, "alternatives", ())
            text = (
                str(alternatives[0].text or "").strip()
                if alternatives
                else ""
            )
            return text, event_type == "final"
        if event_type == "final_refinement":
            normalized = getattr(
                getattr(response, "final_refinement", None),
                "normalized_text",
                None,
            )
            alternatives = getattr(normalized, "alternatives", ())
            text = (
                str(alternatives[0].text or "").strip()
                if alternatives
                else ""
            )
            return text, True
        return "", False


class _YandexBatchSession(_YandexSessionBase):
    _CHUNK_BYTES = 32 * 1024

    def start(self, callbacks: ProviderCallbacks) -> None:
        self._callbacks = callbacks

    def submit_audio(self, frame: AudioFrame) -> None:
        del frame

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult:
        del audio_format
        if self._cancelled.is_set():
            return ProviderFinalResult()
        audio = _read_audio(captured_audio)
        if not audio:
            return ProviderFinalResult()
        pb2 = self._runtime.pb2

        def requests() -> Iterator[Any]:
            yield pb2.StreamingRequest(
                session_options=self._streaming_options(
                    VoiceSessionMode.BATCH
                )
            )
            for offset in range(0, len(audio), self._CHUNK_BYTES):
                yield pb2.StreamingRequest(
                    chunk=pb2.AudioChunk(
                        data=audio[offset : offset + self._CHUNK_BYTES]
                    )
                )

        self._rpc = self._stub.RecognizeStreaming(
            requests(),
            metadata=self._metadata(),
        )
        if self._cancelled.is_set():
            self.request_cancel()
            return ProviderFinalResult()
        texts: list[str] = []
        for response in self._rpc:
            if self._cancelled.is_set():
                return ProviderFinalResult()
            text, final = self._response_text(response)
            if text and final and (not texts or texts[-1] != text):
                texts.append(text)
                if self._callbacks is not None:
                    self._callbacks.on_segment_final(text)
        return ProviderFinalResult(text=" ".join(texts).strip())

    def request_cancel(self) -> None:
        self._cancelled.set()
        cancel = getattr(self._rpc, "cancel", None)
        if callable(cancel):
            cancel()

    def cancel(self) -> None:
        self.request_cancel()

    def close(self) -> None:
        if self._closed:
            return
        self.request_cancel()
        self._close_channel()
        self._callbacks = None
        self._closed = True


class _YandexLiveSession(_YandexSessionBase):
    _QUEUE_LIMIT = 64

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._queue: queue.Queue[bytes] = queue.Queue(
            maxsize=self._QUEUE_LIMIT
        )
        self._finishing = threading.Event()
        self._worker: threading.Thread | None = None
        self._segments: list[str] = []
        self._error: Exception | None = None

    def start(self, callbacks: ProviderCallbacks) -> None:
        self._callbacks = callbacks
        self._worker = threading.Thread(
            target=self._run,
            name="YandexVoiceSession",
            daemon=True,
        )
        self._worker.start()

    def submit_audio(self, frame: AudioFrame) -> None:
        if self._cancelled.is_set() or self._finishing.is_set():
            return
        try:
            self._queue.put_nowait(frame.payload)
        except queue.Full as exc:
            self._cancelled.set()
            raise RuntimeError("Yandex live audio queue is full") from exc

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult:
        del captured_audio, audio_format
        self._finishing.set()
        self._join_worker()
        if self._error is not None:
            raise self._error
        if self._cancelled.is_set():
            return ProviderFinalResult()
        return ProviderFinalResult(text=" ".join(self._segments).strip())

    def request_cancel(self) -> None:
        self._cancelled.set()
        cancel = getattr(self._rpc, "cancel", None)
        if callable(cancel):
            cancel()

    def cancel(self) -> None:
        self.request_cancel()
        self._join_worker()

    def close(self) -> None:
        if self._closed:
            return
        if self._worker is not None and self._worker.is_alive():
            self.cancel()
        self._close_channel()
        self._callbacks = None
        self._closed = True

    def _run(self) -> None:
        try:
            if self._cancelled.is_set():
                return
            self._rpc = self._stub.RecognizeStreaming(
                self._request_iterator(),
                metadata=self._metadata(),
            )
            if self._cancelled.is_set():
                self.request_cancel()
                return
            for response in self._rpc:
                if self._cancelled.is_set():
                    return
                text, final = self._response_text(response)
                if not text:
                    continue
                callbacks = self._callbacks
                if final:
                    if not self._segments or self._segments[-1] != text:
                        self._segments.append(text)
                        if callbacks is not None:
                            callbacks.on_segment_final(text)
                elif callbacks is not None:
                    callbacks.on_partial(text)
        except Exception as exc:
            if not self._cancelled.is_set():
                self._error = exc
                callbacks = self._callbacks
                if callbacks is not None:
                    callbacks.on_error(exc)

    def _request_iterator(self) -> Iterator[Any]:
        pb2 = self._runtime.pb2
        yield pb2.StreamingRequest(
            session_options=self._streaming_options(VoiceSessionMode.LIVE)
        )
        while not self._cancelled.is_set():
            try:
                chunk = self._queue.get(timeout=0.1)
            except queue.Empty:
                if self._finishing.is_set():
                    return
                continue
            if self._cancelled.is_set():
                return
            yield pb2.StreamingRequest(chunk=pb2.AudioChunk(data=chunk))

    def _join_worker(self) -> None:
        worker = self._worker
        if worker is None or worker is threading.current_thread():
            return
        worker.join(timeout=self._close_timeout_seconds)
        if worker.is_alive():
            raise RuntimeError("Yandex live worker did not stop cooperatively")


def _load_yandex_runtime() -> _YandexRuntime:
    return _YandexRuntime(
        grpc=importlib.import_module("grpc"),
        pb2=importlib.import_module("yandex.cloud.ai.stt.v3.stt_pb2"),
        stub_module=importlib.import_module(
            "yandex.cloud.ai.stt.v3.stt_service_pb2_grpc"
        ),
    )


def _read_audio(value: bytes | BinaryIO | None) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    seek = getattr(value, "seek", None)
    read = getattr(value, "read", None)
    if not callable(seek) or not callable(read):
        raise TypeError("Captured audio stream must be seekable")
    seek(0)
    return bytes(read())


__all__ = ["YANDEX_CAPABILITY_DESCRIPTORS", "YandexProviderFactory"]
