"""Google Cloud Speech provider adapter for batch and live sessions."""

from __future__ import annotations

import importlib
import queue
import threading
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterator

from ..contracts import (
    AudioFrame,
    AudioFormat,
    VoiceCapabilityDescriptor,
    VoiceSessionMode,
    VoiceSessionRequest,
)
from ..ports import ProviderCallbacks, ProviderFinalResult


GOOGLE_CAPABILITY_DESCRIPTORS = (
    VoiceCapabilityDescriptor(
        capability_id="voice.google.live",
        provider_id="google",
        mode=VoiceSessionMode.LIVE,
        transport="cloud",
        supports_interim=True,
        default_audio_format=AudioFormat(sample_rate_hz=16_000),
        sample_rate_configurable=True,
        requires_credentials=True,
        maturity="experimental",
    ),
    VoiceCapabilityDescriptor(
        capability_id="voice.google.batch",
        provider_id="google",
        mode=VoiceSessionMode.BATCH,
        transport="cloud",
        supports_interim=False,
        default_audio_format=AudioFormat(sample_rate_hz=16_000),
        sample_rate_configurable=True,
        requires_credentials=True,
        maturity="experimental",
    ),
)


class GoogleProviderFactory:
    provider_id = "google"
    capability_descriptors = GOOGLE_CAPABILITY_DESCRIPTORS

    def __init__(
        self,
        *,
        client_builder: Callable[[dict[str, Any]], tuple[Any, Any]] | None = None,
        close_timeout_seconds: float = 5.0,
    ) -> None:
        self._client_builder = client_builder or _build_google_client
        self._close_timeout_seconds = float(close_timeout_seconds)
        self._closed = False
        self._lock = threading.Lock()

    def supports_mode(self, mode: VoiceSessionMode) -> bool:
        return mode in {VoiceSessionMode.BATCH, VoiceSessionMode.LIVE}

    def create(self, request: VoiceSessionRequest):
        with self._lock:
            if self._closed:
                raise RuntimeError("Google provider factory is closed")
        options = dict(request.provider_options)
        credentials_path = Path(
            str(options.get("google_credentials_path") or "")
        ).expanduser()
        if not credentials_path.is_file():
            raise ValueError(
                f"Google credentials file is missing: {credentials_path}"
            )
        client, speech = self._client_builder(options)
        common = {
            "client": client,
            "speech": speech,
            "request": request,
            "close_timeout_seconds": self._close_timeout_seconds,
        }
        if request.mode is VoiceSessionMode.LIVE:
            return _GoogleLiveSession(**common)
        return _GoogleBatchSession(**common)

    def close(self) -> None:
        with self._lock:
            self._closed = True


class _GoogleSessionBase:
    def __init__(
        self,
        *,
        client,
        speech,
        request: VoiceSessionRequest,
        close_timeout_seconds: float,
    ) -> None:
        self._client = client
        self._speech = speech
        self._request = request
        self._close_timeout_seconds = close_timeout_seconds
        self._callbacks: ProviderCallbacks | None = None
        self._closed = False
        self._client_close_error: BaseException | None = None

    def _recognition_config(self):
        options = self._request.provider_options
        kwargs: dict[str, Any] = {
            "encoding": self._speech.RecognitionConfig.AudioEncoding.LINEAR16,
            "sample_rate_hertz": self._request.audio_format.sample_rate_hz,
            "language_code": self._request.language,
            "audio_channel_count": self._request.audio_format.channels,
        }
        model = str(options.get("model") or "default").strip()
        if model and model != "default":
            kwargs["model"] = model
            if model in {"video", "phone_call"}:
                kwargs["use_enhanced"] = True
        return self._speech.RecognitionConfig(**kwargs)

    def _close_client(self) -> None:
        if self._client_close_error is not None:
            raise RuntimeError("Google transport cleanup is unconfirmed") from self._client_close_error
        transport = getattr(self._client, "transport", None)
        close = getattr(transport, "close", None)
        if callable(close):
            try:
                close()
            except BaseException as exc:
                self._client_close_error = exc
                if not isinstance(exc, Exception):
                    raise
                raise RuntimeError("Google transport cleanup is unconfirmed") from exc


class _GoogleBatchSession(_GoogleSessionBase):
    _RPC_TIMEOUT_SECONDS = 30.0

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._cancelled = threading.Event()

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
        if not audio or self._cancelled.is_set():
            return ProviderFinalResult()
        response = self._client.recognize(
            config=self._recognition_config(),
            audio=self._speech.RecognitionAudio(content=audio),
            timeout=self._RPC_TIMEOUT_SECONDS,
            retry=None,
        )
        if self._cancelled.is_set():
            return ProviderFinalResult()
        texts = _google_response_texts(response)
        callbacks = self._callbacks
        if callbacks is not None:
            for text in texts:
                callbacks.on_segment_final(text)
        return ProviderFinalResult(text=" ".join(texts).strip())

    def request_cancel(self) -> None:
        self._cancelled.set()

    def cancel(self) -> None:
        self.request_cancel()

    def close(self) -> None:
        if self._closed:
            return
        self._close_client()
        self._callbacks = None
        self._closed = True


class _GoogleLiveSession(_GoogleSessionBase):
    _QUEUE_LIMIT = 64

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._queue: queue.Queue[bytes] = queue.Queue(
            maxsize=self._QUEUE_LIMIT
        )
        self._cancelled = threading.Event()
        self._finishing = threading.Event()
        self._worker: threading.Thread | None = None
        self._rpc = None
        self._segments: list[str] = []
        self._error: Exception | None = None

    def start(self, callbacks: ProviderCallbacks) -> None:
        self._callbacks = callbacks
        self._worker = threading.Thread(
            target=self._run,
            name="GoogleVoiceSession",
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
            raise RuntimeError("Google live audio queue is full") from exc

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
        rpc = self._rpc
        cancel = getattr(rpc, "cancel", None)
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
        self._close_client()
        self._callbacks = None
        self._closed = True

    def _run(self) -> None:
        try:
            if self._cancelled.is_set():
                return
            streaming_config = self._speech.StreamingRecognitionConfig(
                config=self._recognition_config(),
                interim_results=bool(
                    self._request.provider_options.get("interim_results", True)
                ),
                single_utterance=bool(
                    self._request.provider_options.get("single_utterance", False)
                ),
            )
            requests = self._request_iterator(streaming_config)
            self._rpc = self._client.streaming_recognize(requests=requests)
            if self._cancelled.is_set():
                self.request_cancel()
                return
            for response in self._rpc:
                if self._cancelled.is_set():
                    return
                for result in getattr(response, "results", ()):
                    alternatives = getattr(result, "alternatives", ())
                    if not alternatives:
                        continue
                    text = str(alternatives[0].transcript or "").strip()
                    if not text:
                        continue
                    callbacks = self._callbacks
                    if bool(getattr(result, "is_final", False)):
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

    def _request_iterator(self, streaming_config) -> Iterator[Any]:
        yield self._speech.StreamingRecognizeRequest(
            streaming_config=streaming_config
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
            yield self._speech.StreamingRecognizeRequest(audio_content=chunk)

    def _join_worker(self) -> None:
        worker = self._worker
        if worker is None or worker is threading.current_thread():
            return
        worker.join(timeout=self._close_timeout_seconds)
        if worker.is_alive():
            raise RuntimeError("Google live worker did not stop cooperatively")


def _build_google_client(options: dict[str, Any]):
    speech = importlib.import_module("google.cloud.speech")
    service_account = importlib.import_module(
        "google.oauth2.service_account"
    )
    credentials = service_account.Credentials.from_service_account_file(
        str(options["google_credentials_path"])
    )
    return speech.SpeechClient(credentials=credentials), speech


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


def _google_response_texts(response) -> list[str]:
    texts: list[str] = []
    for result in getattr(response, "results", ()):
        alternatives = getattr(result, "alternatives", ())
        if alternatives:
            text = str(alternatives[0].transcript or "").strip()
            if text:
                texts.append(text)
    return texts


__all__ = ["GOOGLE_CAPABILITY_DESCRIPTORS", "GoogleProviderFactory"]
