"""OpenAI file and Realtime transcription provider adapter."""

from __future__ import annotations

import base64
import hashlib
import importlib
import io
import json
import logging
import queue
import tempfile
import threading
import time
import unicodedata
import wave
from typing import Any, BinaryIO, Callable
from urllib.parse import urlencode

from ..contracts import (
    AudioFrame,
    AudioFormat,
    VoiceCapabilityDescriptor,
    VoiceSessionMode,
    VoiceSessionRequest,
)
from ..ports import ProviderCallbacks, ProviderFinalResult


OPENAI_BATCH_MODEL = "gpt-transcribe"
OPENAI_BATCH_MODEL_CATALOG = (
    "gpt-transcribe",
    "gpt-4o-transcribe",
    "gpt-4o-mini-transcribe",
    "gpt-4o-mini-transcribe-2025-12-15",
    "whisper-1",
    "gpt-4o-transcribe-diarize",
)
OPENAI_REALTIME_TRANSCRIPTION_MODEL = "gpt-live-transcribe"
OPENAI_REALTIME_TRANSCRIPTION_MODELS = (
    OPENAI_REALTIME_TRANSCRIPTION_MODEL,
    "gpt-transcribe",
)
OPENAI_FINAL_REVIEW_MODELS = (
    "gpt-transcribe",
    "gpt-4o-transcribe",
    "gpt-4o-mini-transcribe",
)
OPENAI_FINAL_REVIEW_MODES = ("off", "suspicious", "always")
# Compatibility alias for consumers that imported the earlier constant. The
# value selects the input transcription model in session.update; the WebSocket
# itself is opened with intent=transcription.
OPENAI_REALTIME_SESSION_MODEL = OPENAI_REALTIME_TRANSCRIPTION_MODEL
# Compatibility export: this setting has always represented the input
# transcription model, not the Realtime session transport model.
OPENAI_REALTIME_MODEL = OPENAI_REALTIME_TRANSCRIPTION_MODEL
OPENAI_CAPABILITY_DESCRIPTORS = (
    VoiceCapabilityDescriptor(
        capability_id="voice.openai.live",
        provider_id="openai",
        mode=VoiceSessionMode.LIVE,
        transport="cloud",
        supports_interim=True,
        default_audio_format=AudioFormat(sample_rate_hz=24_000),
        sample_rate_configurable=False,
        requires_credentials=True,
        maturity="experimental",
    ),
    VoiceCapabilityDescriptor(
        capability_id="voice.openai.batch",
        provider_id="openai",
        mode=VoiceSessionMode.BATCH,
        transport="cloud",
        supports_interim=False,
        default_audio_format=AudioFormat(sample_rate_hz=16_000),
        sample_rate_configurable=True,
        requires_credentials=True,
        maturity="experimental",
    ),
)


logger = logging.getLogger(__name__)


class _OpenAICloseStage:
    """Retain one native owner; an ambiguous close cannot become a no-op receipt."""

    def __init__(self, label: str) -> None:
        self._label = label
        self._resource = None
        self._closed = False
        self._error: BaseException | None = None
        self._lock = threading.Lock()

    def close(self, resource) -> None:
        if resource is None:
            return
        with self._lock:
            if self._resource is None:
                self._resource = resource
            elif self._resource is not resource:
                raise RuntimeError(f"{self._label} cleanup owner changed")
            if self._error is not None:
                raise RuntimeError(f"{self._label} cleanup is unconfirmed") from self._error
            if self._closed:
                return
            try:
                resource.close()
            except BaseException as exc:
                # OpenAI/HTTPX marks its public is_closed flag before closing
                # transports. Neither that flag nor a later no-op proves release.
                self._error = exc
                if not isinstance(exc, Exception):
                    raise
                raise RuntimeError(f"{self._label} cleanup is unconfirmed") from exc
            self._closed = True


class OpenAIProviderFactory:
    provider_id = "openai"
    capability_descriptors = OPENAI_CAPABILITY_DESCRIPTORS

    def __init__(
        self,
        *,
        client_builder: Callable[[str], Any] | None = None,
        websocket_connect: Callable[..., Any] | None = None,
        litellm_transcribe: Callable[..., Any] | None = None,
        litellm_usage_sink: Callable[[dict[str, Any]], None] | None = None,
        close_timeout_seconds: float = 10.0,
    ) -> None:
        self._client_builder = client_builder or _build_openai_client
        self._websocket_connect = websocket_connect or _connect_websocket
        self._litellm_transcribe = litellm_transcribe or _transcribe_with_litellm
        self._litellm_usage_sink = litellm_usage_sink
        self._close_timeout_seconds = float(close_timeout_seconds)
        self._closed = False
        self._lock = threading.Lock()

    def supports_mode(self, mode: VoiceSessionMode) -> bool:
        return mode in {VoiceSessionMode.BATCH, VoiceSessionMode.LIVE}

    def create(self, request: VoiceSessionRequest):
        with self._lock:
            if self._closed:
                raise RuntimeError("OpenAI provider factory is closed")
        route = str(request.provider_options.get("route") or "openai").strip()
        if route == "litellm":
            if request.mode is not VoiceSessionMode.BATCH:
                raise ValueError("External LiteLLM transcription supports Batch only")
            return _LiteLLMBatchSession(
                request=request,
                transcribe=self._litellm_transcribe,
                usage_sink=self._litellm_usage_sink,
            )
        if route != "openai":
            raise ValueError("Unknown OpenAI speech route")
        api_key = str(request.provider_options.get("api_key") or "").strip()
        if not api_key:
            raise ValueError("OpenAI API key is required")
        if request.mode is VoiceSessionMode.LIVE:
            if (
                request.audio_format.sample_rate_hz != 24_000
                or request.audio_format.channels != 1
                or request.audio_format.sample_width_bytes != 2
            ):
                raise ValueError(
                    "OpenAI Realtime transcription requires mono PCM16 at 24 kHz"
                )
            return _OpenAIRealtimeSession(
                request=request,
                api_key=api_key,
                client_builder=self._client_builder,
                websocket_connect=self._websocket_connect,
                close_timeout_seconds=self._close_timeout_seconds,
            )
        return _OpenAIBatchSession(
            request=request,
            client=self._client_builder(api_key),
        )

    def close(self) -> None:
        with self._lock:
            self._closed = True


class _OpenAIBatchSession:
    def __init__(self, *, request: VoiceSessionRequest, client) -> None:
        self._request = request
        self._client = client
        self._callbacks: ProviderCallbacks | None = None
        self._closed = False
        self._closing = False
        self._client_close = _OpenAICloseStage("OpenAI batch client")

    def start(self, callbacks: ProviderCallbacks) -> None:
        if self._closing:
            raise RuntimeError("OpenAI batch session is closing")
        self._callbacks = callbacks

    def submit_audio(self, frame: AudioFrame) -> None:
        del frame

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult:
        if self._closing:
            raise RuntimeError("OpenAI batch session is closing")
        audio = _read_audio(captured_audio)
        if not audio:
            return ProviderFinalResult()
        payload = _wav_file(audio, audio_format)
        options = self._request.provider_options
        model = _openai_model_id(
            options.get("model"),
            default=OPENAI_BATCH_MODEL,
        )
        kwargs: dict[str, Any] = {
            "model": model,
            "file": payload,
        }
        language = _language_code(self._request.language)
        if language:
            if model == "gpt-transcribe":
                kwargs["extra_body"] = {"languages": [language]}
            else:
                kwargs["language"] = language
        if model == "gpt-4o-transcribe-diarize":
            kwargs["response_format"] = "diarized_json"
            kwargs["chunking_strategy"] = "auto"
        response = self._client.audio.transcriptions.create(**kwargs)
        text = str(
            response.get("text", "")
            if isinstance(response, dict)
            else getattr(response, "text", "")
        ).strip()
        if text and self._callbacks is not None:
            self._callbacks.on_segment_final(text)
        return ProviderFinalResult(text=text)

    def request_cancel(self) -> None:
        return None

    def cancel(self) -> None:
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closing = True
        self._client_close.close(self._client)
        self._callbacks = None
        self._closed = True


class _LiteLLMBatchSession:
    """Batch transcription using the same route and fields as the UI probe."""

    def __init__(
        self,
        *,
        request: VoiceSessionRequest,
        transcribe: Callable[..., Any],
        usage_sink: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        self._request = request
        self._transcribe = transcribe
        self._usage_sink = usage_sink
        self._callbacks: ProviderCallbacks | None = None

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
        audio = _read_audio(captured_audio)
        if not audio:
            return ProviderFinalResult()
        options = self._request.provider_options
        model = str(options.get("model") or "").strip()
        if not model or model.lower() == "auto":
            raise ValueError("LiteLLM transcription model is not configured")
        wav = _wav_file(audio, audio_format)
        kwargs: dict[str, Any] = {
            "model": model,
            "file": ("audio.wav", wav.getvalue(), "audio/wav"),
            "timeout": 60.0,
        }
        language = _language_code(self._request.language)
        if language:
            kwargs["language"] = language
        for option in ("api_base", "api_version", "custom_llm_provider", "provider_api_key"):
            value = str(options.get(option) or "").strip()
            if value:
                kwargs["api_key" if option == "provider_api_key" else option] = value
        retries = int(options.get("max_retries") or 0)
        if retries > 0:
            kwargs["max_retries"] = retries
        started = time.perf_counter()
        provider_id = str(options.get("custom_llm_provider") or model.partition("/")[0]).strip()
        recorded_seconds = round(len(audio) / audio_format.bytes_per_second)
        try:
            response = self._transcribe(**kwargs)
        except Exception as exc:
            self._record_usage(
                provider_id=provider_id,
                model=model,
                duration_seconds=recorded_seconds,
                latency_ms=round((time.perf_counter() - started) * 1000),
                status="error",
                error_code=type(exc).__name__,
            )
            raise
        usage = _response_field(response, "usage")
        hidden = _response_field(response, "_hidden_params")
        cost = _response_field(hidden, "response_cost")
        if cost is None:
            cost = _response_field(hidden, "cost")
        try:
            cost_usd = float(cost) if cost is not None else None
        except (TypeError, ValueError):
            cost_usd = None
        self._record_usage(
            provider_id=provider_id,
            model=model,
            duration_seconds=recorded_seconds,
            input_tokens=_usage_int(usage, "input_tokens"),
            output_tokens=_usage_int(usage, "output_tokens"),
            total_tokens=_usage_int(usage, "total_tokens"),
            cost_usd=cost_usd,
            latency_ms=round((time.perf_counter() - started) * 1000),
            status="ok",
        )
        text = str(
            response.get("text", "")
            if isinstance(response, dict)
            else getattr(response, "text", "")
        ).strip()
        if text and self._callbacks is not None:
            self._callbacks.on_segment_final(text)
        return ProviderFinalResult(text=text)

    def _record_usage(self, **event) -> None:
        if self._usage_sink is None:
            return
        try:
            self._usage_sink(event)
        except Exception:
            logger.debug("Could not record local LiteLLM voice usage", exc_info=True)

    def request_cancel(self) -> None:
        return None

    def cancel(self) -> None:
        return None

    def close(self) -> None:
        self._callbacks = None


def _response_field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _usage_int(usage: Any, name: str) -> int:
    try:
        return max(0, int(_response_field(usage, name) or 0))
    except (TypeError, ValueError):
        return 0


class _OpenAIRealtimeSession:
    _QUEUE_LIMIT = 64

    def __init__(
        self,
        *,
        request: VoiceSessionRequest,
        api_key: str,
        client_builder: Callable[[str], Any],
        websocket_connect: Callable[..., Any],
        close_timeout_seconds: float,
    ) -> None:
        self._request = request
        self._api_key = api_key
        self._client_builder = client_builder
        self._websocket_connect = websocket_connect
        self._close_timeout_seconds = close_timeout_seconds
        self._callbacks: ProviderCallbacks | None = None
        self._ws = None
        self._socket_close = _OpenAICloseStage("OpenAI Realtime socket")
        self._review_audio_close = _OpenAICloseStage("OpenAI review audio")
        self._review_client = None
        self._review_client_close = _OpenAICloseStage("OpenAI review client")
        self._cleanup_lock = threading.Lock()
        self._queue: queue.Queue[bytes] = queue.Queue(
            maxsize=self._QUEUE_LIMIT
        )
        self._sender: threading.Thread | None = None
        self._receiver: threading.Thread | None = None
        self._cancelled = threading.Event()
        self._finishing = threading.Event()
        self._completed = threading.Event()
        self._audio_submitted = False
        self._final_text = ""
        self._partials: dict[str, str] = {}
        self._error: Exception | None = None
        self._closed = False
        self._final_review_mode = _final_review_mode(
            request.provider_options.get("final_review")
        )
        self._review_audio: BinaryIO | None = (
            tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
            if self._final_review_mode != "off"
            else None
        )

    def start(self, callbacks: ProviderCallbacks) -> None:
        if self._cancelled.is_set():
            raise RuntimeError("OpenAI Realtime session is closing")
        self._callbacks = callbacks
        transcription_model = normalize_openai_realtime_transcription_model(
            self._request.provider_options.get("realtime_model")
        )
        query = urlencode({"intent": "transcription"})
        safety_id = hashlib.sha256(
            self._request.consumer_request_id.encode("utf-8")
        ).hexdigest()
        self._ws = self._websocket_connect(
            f"wss://api.openai.com/v1/realtime?{query}",
            additional_headers={
                "Authorization": f"Bearer {self._api_key}",
                "OpenAI-Safety-Identifier": safety_id,
            },
            open_timeout=self._close_timeout_seconds,
            close_timeout=self._close_timeout_seconds,
            max_size=2 * 1024 * 1024,
            max_queue=16,
        )
        if self._cancelled.is_set():
            self._close_socket()
            return
        self._ws.send(json.dumps(self._session_update(transcription_model)))
        self._await_session_updated()
        self._sender = threading.Thread(
            target=self._send_loop,
            name="OpenAIVoiceSender",
            daemon=True,
        )
        self._receiver = threading.Thread(
            target=self._receive_loop,
            name="OpenAIVoiceReceiver",
            daemon=True,
        )
        self._sender.start()
        self._receiver.start()

    def submit_audio(self, frame: AudioFrame) -> None:
        if self._cancelled.is_set() or self._finishing.is_set():
            return
        try:
            self._queue.put_nowait(frame.payload)
            self._audio_submitted = True
            if self._review_audio is not None:
                self._review_audio.write(frame.payload)
        except queue.Full as exc:
            self._cancelled.set()
            raise RuntimeError("OpenAI Realtime audio queue is full") from exc

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult:
        del captured_audio
        if not self._audio_submitted:
            self._completed.set()
            return ProviderFinalResult()
        self._finishing.set()
        self._join_thread(self._sender, "OpenAI Realtime sender")
        if not self._completed.wait(timeout=self._close_timeout_seconds):
            raise RuntimeError(
                "OpenAI Realtime transcription did not complete in time"
            )
        if self._error is not None:
            raise self._error
        self._close_socket()
        self._join_thread(self._receiver, "OpenAI Realtime receiver")
        if self._cancelled.is_set():
            return ProviderFinalResult()
        final_text = self._final_text
        if self._should_run_final_review(final_text):
            reviewed_text = self._run_final_review(audio_format)
            if reviewed_text:
                final_text = reviewed_text
        return ProviderFinalResult(text=final_text)

    def request_cancel(self) -> None:
        self._cancelled.set()
        self._completed.set()
        self._close_socket()

    def cancel(self) -> None:
        self.request_cancel()
        self._join_thread(self._sender, "OpenAI Realtime sender")
        self._join_thread(self._receiver, "OpenAI Realtime receiver")

    def close(self) -> None:
        with self._cleanup_lock:
            if self._closed:
                return
            self._cancelled.set()
            self._completed.set()
            errors = []

            def cleanup(callback):
                try:
                    callback()
                except Exception as exc:
                    errors.append(exc)

            cleanup(self._close_socket)
            for thread, label in ((self._sender, "OpenAI Realtime sender"),
                                  (self._receiver, "OpenAI Realtime receiver")):
                cleanup(lambda: self._join_thread(thread, label))
            # A pending worker can still use callbacks/audio. Keep them until
            # termination is observed, even if other cleanup stages succeeded.
            if not any(thread is not None and thread.is_alive()
                       for thread in (self._sender, self._receiver)):
                cleanup(lambda: self._review_client_close.close(self._review_client))
                cleanup(self._close_review_audio)
            if errors:
                raise ExceptionGroup("OpenAI Realtime cleanup is incomplete", errors)
            self._callbacks = None
            self._closed = True

    def _session_update(self, transcription_model: str) -> dict[str, Any]:
        transcription: dict[str, Any] = {"model": transcription_model}
        if transcription_model == OPENAI_REALTIME_TRANSCRIPTION_MODEL:
            transcription["delay"] = _realtime_delay(
                self._request.provider_options.get("delay")
            )
        languages = self._configured_languages()
        if languages:
            transcription["languages"] = languages
        prompt = str(
            self._request.provider_options.get("prompt") or ""
        ).strip()
        if prompt:
            transcription["prompt"] = prompt
        keywords = _keyword_list(
            self._request.provider_options.get("keywords")
        )
        if keywords:
            transcription["keywords"] = keywords
        return {
            "type": "session.update",
            "session": {
                "type": "transcription",
                "audio": {
                    "input": {
                        "format": {"type": "audio/pcm", "rate": 24_000},
                        "transcription": transcription,
                        "turn_detection": None,
                    }
                },
            },
        }

    def _should_run_final_review(self, text: str) -> bool:
        if self._final_review_mode == "always":
            return True
        if self._final_review_mode != "suspicious":
            return False
        return _transcript_needs_review(text, self._configured_languages())

    def _run_final_review(self, audio_format: AudioFormat) -> str:
        audio = _read_audio(self._review_audio)
        if not audio:
            return ""
        options = self._request.provider_options
        model = _openai_final_review_model(
            options.get("final_review_model")
        )
        try:
            if self._review_client is not None:
                raise RuntimeError("OpenAI final review client already exists")
            self._review_client = self._client_builder(self._api_key)
            kwargs = _final_review_request(
                audio=audio,
                audio_format=audio_format,
                model=model,
                languages=self._configured_languages(),
                prompt=str(options.get("prompt") or "").strip(),
                keywords=_keyword_list(options.get("keywords")),
            )
            response = self._review_client.audio.transcriptions.create(**kwargs)
            return str(
                response.get("text", "")
                if isinstance(response, dict)
                else getattr(response, "text", "")
            ).strip()
        except Exception:
            logger.warning(
                "OpenAI Realtime final review failed; keeping live transcript: model=%s",
                model,
                exc_info=True,
            )
            return ""
        finally:
            self._review_client_close.close(self._review_client)

    def _configured_languages(self) -> list[str]:
        options = self._request.provider_options
        if "languages" in options:
            return _language_list(options.get("languages"))
        language = _language_code(self._request.language)
        return [language] if language else []

    def _close_review_audio(self) -> None:
        self._review_audio_close.close(self._review_audio)

    def _await_session_updated(self) -> None:
        while True:
            event = _json_event(
                self._ws.recv(timeout=self._close_timeout_seconds)
            )
            event_type = str(event.get("type") or "")
            if event_type == "session.updated":
                return
            if event_type == "error":
                raise RuntimeError(_openai_error_message(event))

    def _send_loop(self) -> None:
        try:
            while not self._cancelled.is_set():
                try:
                    chunk = self._queue.get(timeout=0.1)
                except queue.Empty:
                    if self._cancelled.is_set():
                        return
                    if not self._finishing.is_set():
                        continue
                    self._ws.send(
                        json.dumps({"type": "input_audio_buffer.commit"})
                    )
                    return
                if self._cancelled.is_set():
                    return
                self._ws.send(
                    json.dumps(
                        {
                            "type": "input_audio_buffer.append",
                            "audio": base64.b64encode(chunk).decode("ascii"),
                        }
                    )
                )
        except Exception as exc:
            if not self._cancelled.is_set():
                self._set_error(exc)

    def _receive_loop(self) -> None:
        try:
            while not self._cancelled.is_set():
                event = _json_event(self._ws.recv())
                event_type = str(event.get("type") or "")
                if event_type == (
                    "conversation.item.input_audio_transcription.delta"
                ):
                    item_id = str(event.get("item_id") or "")
                    current = self._partials.get(item_id, "")
                    current += str(event.get("delta") or "")
                    self._partials[item_id] = current
                    if current and self._callbacks is not None:
                        self._callbacks.on_partial(current)
                elif event_type == (
                    "conversation.item.input_audio_transcription.completed"
                ):
                    text = str(event.get("transcript") or "").strip()
                    if text:
                        self._final_text = text
                        if self._callbacks is not None:
                            self._callbacks.on_segment_final(text)
                    self._completed.set()
                    return
                elif event_type == "error":
                    raise RuntimeError(_openai_error_message(event))
        except Exception as exc:
            if not self._cancelled.is_set():
                self._set_error(exc)

    def _set_error(self, exc: Exception) -> None:
        self._error = exc
        self._completed.set()
        callbacks = self._callbacks
        if callbacks is not None:
            callbacks.on_error(exc)

    def _close_socket(self) -> None:
        self._socket_close.close(self._ws)

    def _join_thread(
        self,
        thread: threading.Thread | None,
        label: str,
    ) -> None:
        if thread is None:
            return
        if thread is threading.current_thread():
            raise RuntimeError(f"{label} cleanup is pending on its own worker")
        thread.join(timeout=self._close_timeout_seconds)
        if thread.is_alive():
            raise RuntimeError(f"{label} did not stop cooperatively")


def _build_openai_client(api_key: str):
    openai = importlib.import_module("openai")
    return openai.OpenAI(api_key=api_key)


def _connect_websocket(url: str, **kwargs):
    client = importlib.import_module("websockets.sync.client")
    return client.connect(url, **kwargs)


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


def _wav_file(audio: bytes, audio_format: AudioFormat) -> io.BytesIO:
    payload = io.BytesIO()
    with wave.open(payload, "wb") as wav_file:
        wav_file.setnchannels(audio_format.channels)
        wav_file.setsampwidth(audio_format.sample_width_bytes)
        wav_file.setframerate(audio_format.sample_rate_hz)
        wav_file.writeframes(audio)
    payload.seek(0)
    payload.name = "audio.wav"
    return payload


def _language_code(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized or normalized == "auto":
        return ""
    return normalized.split("-", 1)[0]


def _transcribe_with_litellm(**kwargs: Any) -> Any:
    from voice_control.utils.litellm_logging import suppress_litellm_payload_logging
    from litellm import transcription

    with suppress_litellm_payload_logging():
        return transcription(**kwargs)


def normalize_openai_hint_values(value: object) -> tuple[str, ...]:
    """Normalize list-like OpenAI transcription hints without changing case."""

    if isinstance(value, str):
        items = value.replace("\r", "\n").replace("\n", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = ()
    normalized: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        normalized.append(text)
    return tuple(normalized)


def _language_list(value: object) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for item in normalize_openai_hint_values(value):
        language = str(item or "").strip().lower()
        if not language or language == "auto" or language in seen:
            continue
        seen.add(language)
        normalized.append(language)
    return normalized


def _keyword_list(value: object) -> list[str]:
    keywords = list(normalize_openai_hint_values(value))
    invalid = [
        keyword
        for keyword in keywords
        if any(character in keyword for character in "<>\r\n")
    ]
    if invalid:
        raise ValueError(
            "OpenAI transcription keywords cannot contain <, >, CR, or LF"
        )
    return keywords


def _realtime_delay(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in {"minimal", "low", "medium", "high", "xhigh"}:
        return "high"
    return normalized


def _final_review_mode(value: object) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in OPENAI_FINAL_REVIEW_MODES else "off"


def _openai_final_review_model(value: object) -> str:
    normalized = _openai_model_id(value, default=OPENAI_BATCH_MODEL)
    if normalized not in OPENAI_FINAL_REVIEW_MODELS:
        return OPENAI_BATCH_MODEL
    return normalized


def _final_review_request(
    *,
    audio: bytes,
    audio_format: AudioFormat,
    model: str,
    languages: list[str],
    prompt: str,
    keywords: list[str],
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "file": _wav_file(audio, audio_format),
    }
    if prompt:
        kwargs["prompt"] = prompt
    if model == OPENAI_BATCH_MODEL:
        extra_body: dict[str, Any] = {}
        if languages:
            extra_body["languages"] = languages
        if keywords:
            extra_body["keywords"] = keywords
        if extra_body:
            kwargs["extra_body"] = extra_body
    elif languages:
        kwargs["language"] = languages[0]
    return kwargs


_LANGUAGE_SCRIPTS: dict[str, set[str]] = {
    "ru": {"CYRILLIC"},
    "uk": {"CYRILLIC"},
    "be": {"CYRILLIC"},
    "bg": {"CYRILLIC"},
    "en": {"LATIN"},
    "de": {"LATIN"},
    "fr": {"LATIN"},
    "es": {"LATIN"},
    "it": {"LATIN"},
    "pt": {"LATIN"},
    "zh": {"CJK"},
    "cmn": {"CJK"},
    "yue": {"CJK"},
    "ja": {"CJK", "HIRAGANA", "KATAKANA"},
    "ko": {"CJK", "HANGUL"},
    "ar": {"ARABIC"},
    "he": {"HEBREW"},
    "th": {"THAI"},
}
_SCRIPT_MARKERS = (
    "CYRILLIC",
    "LATIN",
    "CJK",
    "HIRAGANA",
    "KATAKANA",
    "HANGUL",
    "ARABIC",
    "HEBREW",
    "THAI",
    "DEVANAGARI",
)


def _transcript_needs_review(text: str, languages: list[str]) -> bool:
    if not str(text or "").strip():
        return True
    expected_scripts: set[str] = set()
    for language in languages:
        base_code = language.lower().split("-", 1)[0]
        expected_scripts.update(_LANGUAGE_SCRIPTS.get(base_code, ()))
    if not expected_scripts:
        return False
    unexpected_count = 0
    for character in text:
        if not character.isalpha():
            continue
        unicode_name = unicodedata.name(character, "")
        script = next(
            (marker for marker in _SCRIPT_MARKERS if marker in unicode_name),
            "",
        )
        if script and script not in expected_scripts:
            unexpected_count += 1
            if unexpected_count >= 2:
                return True
    return False


def _openai_model_id(value: object, *, default: str) -> str:
    normalized = str(value or "").strip()
    if normalized.lower().startswith("openai/"):
        normalized = normalized.split("/", 1)[1].strip()
    if not normalized or normalized.lower() == "auto":
        return default
    return normalized


def normalize_openai_realtime_transcription_model(value: object) -> str:
    """Return a model that can create a transcription-only Realtime session."""

    normalized = _openai_model_id(
        value,
        default=OPENAI_REALTIME_TRANSCRIPTION_MODEL,
    ).lower()
    if normalized not in OPENAI_REALTIME_TRANSCRIPTION_MODELS:
        return OPENAI_REALTIME_TRANSCRIPTION_MODEL
    return normalized


def _json_event(raw: str | bytes) -> dict[str, Any]:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise RuntimeError("OpenAI Realtime returned a non-object event")
    return value


def _openai_error_message(event: dict[str, Any]) -> str:
    error = event.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or "realtime_error")
        message = str(error.get("message") or "OpenAI Realtime error")
        return f"OpenAI Realtime error [{code}]: {message}"
    return "OpenAI Realtime returned an error event"


__all__ = [
    "OPENAI_BATCH_MODEL",
    "OPENAI_BATCH_MODEL_CATALOG",
    "OPENAI_CAPABILITY_DESCRIPTORS",
    "OPENAI_FINAL_REVIEW_MODELS",
    "OPENAI_REALTIME_MODEL",
    "OPENAI_REALTIME_SESSION_MODEL",
    "OPENAI_REALTIME_TRANSCRIPTION_MODEL",
    "OPENAI_REALTIME_TRANSCRIPTION_MODELS",
    "OpenAIProviderFactory",
    "normalize_openai_hint_values",
    "normalize_openai_realtime_transcription_model",
]
