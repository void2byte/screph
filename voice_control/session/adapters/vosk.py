"""Session-local Vosk adapters with an immutable model cache."""

from __future__ import annotations

import importlib
import json
import queue
import threading
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from voice_control.utils.vosk_paths import find_vosk_model_layout_issues

from ..contracts import AudioFormat, AudioFrame, VoiceSessionMode, VoiceSessionRequest
from ..ports import ProviderCallbacks, ProviderFinalResult
from ..selection import VOSK_CAPABILITY_DESCRIPTORS


class _ModelLoad:
    def __init__(self) -> None:
        self.ready = threading.Event()
        self.model = None
        self.error: Exception | None = None
        self.thread: threading.Thread | None = None


class _VoskModelLoadCancelled(RuntimeError):
    pass


class VoskProviderFactory:
    provider_id = "vosk"
    capability_descriptors = VOSK_CAPABILITY_DESCRIPTORS

    def __init__(
        self,
        *,
        model_load_close_timeout_seconds: float = 5.0,
    ) -> None:
        if model_load_close_timeout_seconds <= 0:
            raise ValueError(
                "model_load_close_timeout_seconds must be positive"
            )
        self._model_lock = threading.Lock()
        self._api_lock = threading.Lock()
        self._models: dict[str, object] = {}
        self._model_loading: tuple[str, _ModelLoad] | None = None
        self._vosk_api: tuple[Any, Any, Any] | None = None
        self._model_load_close_timeout_seconds = float(
            model_load_close_timeout_seconds
        )
        self._closed = False
        self._close_complete = False

    def supports_mode(self, mode: VoiceSessionMode) -> bool:
        return any(
            descriptor.mode is mode
            for descriptor in self.capability_descriptors
        )

    def create(self, request: VoiceSessionRequest):
        with self._model_lock:
            if self._closed:
                raise RuntimeError("Vosk provider factory is closed")
        model_path = _validated_model_path(request)
        if request.audio_format.encoding != "pcm_s16le":
            raise ValueError("Vosk requires pcm_s16le audio")
        if request.audio_format.channels != 1:
            raise ValueError("Vosk requires mono audio")
        if bool(request.provider_options.get("punctuation_enabled", False)):
            raise ValueError(
                "Downloaded executable punctuation models are disabled "
                "in the secure voice session path"
            )
        common = {
            "factory": self,
            "model_path": model_path,
            "sample_rate_hz": request.audio_format.sample_rate_hz,
        }
        if request.mode is VoiceSessionMode.LIVE:
            return _VoskLiveSession(**common)
        return _VoskBatchSession(**common)

    def _get_model(
        self,
        model_path: Path,
        cancel_requested: threading.Event,
    ):
        key = str(model_path)
        while True:
            if cancel_requested.is_set():
                raise _VoskModelLoadCancelled("Vosk model load was cancelled")
            with self._model_lock:
                if self._closed:
                    raise _VoskModelLoadCancelled(
                        "Vosk provider factory is closed"
                    )
                model = self._models.get(key)
                if model is not None:
                    return model
                active_load = self._model_loading
                start_load = active_load is None
                if start_load:
                    loading = _ModelLoad()
                    active_key = key
                    self._model_loading = (key, loading)
                else:
                    active_key, loading = active_load

            if start_load:
                thread = threading.Thread(
                    target=self._load_model,
                    args=(key, loading),
                    name="VoskModelLoad",
                    daemon=True,
                )
                try:
                    with self._model_lock:
                        if self._closed:
                            raise _VoskModelLoadCancelled(
                                "Vosk provider factory is closed"
                            )
                        loading.thread = thread
                        thread.start()
                except Exception as exc:
                    with self._model_lock:
                        if self._model_loading == (key, loading):
                            self._model_loading = None
                        loading.error = exc
                        loading.ready.set()

            while not loading.ready.wait(timeout=0.05):
                if cancel_requested.is_set():
                    raise _VoskModelLoadCancelled(
                        "Vosk model load was cancelled"
                    )
                with self._model_lock:
                    if self._closed:
                        raise _VoskModelLoadCancelled(
                            "Vosk provider factory is closed"
                        )
            if cancel_requested.is_set():
                raise _VoskModelLoadCancelled("Vosk model load was cancelled")
            with self._model_lock:
                if self._closed:
                    raise _VoskModelLoadCancelled(
                        "Vosk provider factory is closed"
                    )
            if active_key != key:
                continue
            if loading.error is not None:
                raise RuntimeError(
                    "Vosk model could not be loaded"
                ) from loading.error
            if loading.model is None:
                raise RuntimeError("Vosk model loader returned no model")
            return loading.model

    def _load_model(self, key: str, loading: _ModelLoad) -> None:
        try:
            Model, _KaldiRecognizer, SetLogLevel = self._load_api()
            SetLogLevel(-1)
            model = Model(key)
            with self._model_lock:
                if self._closed:
                    loading.error = _VoskModelLoadCancelled(
                        "Vosk provider factory is closed"
                    )
                else:
                    # Native Vosk models are large. Active sessions retain
                    # their own model reference; the factory cache keeps only
                    # the most recently loaded immutable model.
                    self._models.clear()
                    self._models[key] = model
                    loading.model = model
        except Exception as exc:
            with self._model_lock:
                loading.error = exc
        finally:
            with self._model_lock:
                if self._model_loading == (key, loading):
                    self._model_loading = None
                loading.ready.set()

    def _new_recognizer(self, model, sample_rate_hz: int):
        _Model, KaldiRecognizer, _SetLogLevel = self._load_api()
        recognizer = KaldiRecognizer(model, sample_rate_hz)
        recognizer.SetWords(True)
        return recognizer

    def _load_api(self):
        with self._api_lock:
            if self._vosk_api is None:
                try:
                    module = importlib.import_module("vosk")
                except ImportError as exc:
                    raise RuntimeError(
                        "Vosk runtime is unavailable; install or repair voice.local"
                    ) from exc
                self._vosk_api = (
                    module.Model,
                    module.KaldiRecognizer,
                    module.SetLogLevel,
                )
            return self._vosk_api

    def close(self) -> None:
        with self._model_lock:
            if self._close_complete:
                return
            self._closed = True
            self._models.clear()
            active_load = self._model_loading
            loader = active_load[1].thread if active_load is not None else None

        if loader is not None and loader.is_alive():
            loader.join(timeout=self._model_load_close_timeout_seconds)
            if loader.is_alive():
                raise RuntimeError(
                    "Vosk model loader did not stop cooperatively"
                )

        with self._model_lock:
            self._models.clear()
            if (
                active_load is not None
                and self._model_loading == active_load
                and active_load[1].ready.is_set()
            ):
                self._model_loading = None
            self._close_complete = True
        with self._api_lock:
            self._vosk_api = None


class _VoskBatchSession:
    def __init__(
        self,
        *,
        factory: VoskProviderFactory,
        model_path: Path,
        sample_rate_hz: int,
    ) -> None:
        self._factory = factory
        self._model_path = model_path
        self._sample_rate_hz = sample_rate_hz
        self._model = None
        self._callbacks: ProviderCallbacks | None = None
        self._cancelled = threading.Event()
        self._closed = False

    def start(self, callbacks: ProviderCallbacks) -> None:
        self._callbacks = callbacks
        self._model = self._factory._get_model(
            self._model_path,
            self._cancelled,
        )

    def submit_audio(self, frame: AudioFrame) -> None:
        del frame

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult:
        if self._model is None:
            raise RuntimeError("Vosk batch session was not started")
        if self._cancelled.is_set():
            return ProviderFinalResult()
        recognizer = None
        texts: list[str] = []
        chunk_bytes = 4000 * audio_format.frame_size_bytes
        for chunk in _iter_captured_audio(captured_audio, chunk_bytes):
            if self._cancelled.is_set():
                return ProviderFinalResult()
            if recognizer is None:
                recognizer = self._factory._new_recognizer(
                    self._model,
                    self._sample_rate_hz,
                )
            if recognizer.AcceptWaveform(chunk):
                text = _result_text(recognizer.Result())
                if text:
                    texts.append(text)
                    if self._callbacks is not None:
                        self._callbacks.on_segment_final(text)
        if recognizer is None:
            return ProviderFinalResult()
        final_text = _result_text(recognizer.FinalResult())
        if final_text and (not texts or texts[-1] != final_text):
            texts.append(final_text)
            if self._callbacks is not None:
                self._callbacks.on_segment_final(final_text)
        return ProviderFinalResult(text=" ".join(texts).strip())

    def request_cancel(self) -> None:
        self._cancelled.set()

    def cancel(self) -> None:
        self.request_cancel()

    def close(self) -> None:
        self._closed = True
        self._model = None
        self._callbacks = None


class _VoskLiveSession:
    _QUEUE_LIMIT = 64

    def __init__(
        self,
        *,
        factory: VoskProviderFactory,
        model_path: Path,
        sample_rate_hz: int,
    ) -> None:
        self._factory = factory
        self._model_path = model_path
        self._sample_rate_hz = sample_rate_hz
        self._callbacks: ProviderCallbacks | None = None
        self._recognizer = None
        self._queue: queue.Queue[AudioFrame | None] = queue.Queue(
            maxsize=self._QUEUE_LIMIT
        )
        self._cancelled = threading.Event()
        self._finishing = threading.Event()
        self._worker: threading.Thread | None = None
        self._segments: list[str] = []
        self._last_partial = ""
        self._lock = threading.RLock()
        self._closed = False

    def start(self, callbacks: ProviderCallbacks) -> None:
        with self._lock:
            if self._worker is not None:
                raise RuntimeError("Vosk live session is already started")
            self._callbacks = callbacks
            model = self._factory._get_model(
                self._model_path,
                self._cancelled,
            )
            self._recognizer = self._factory._new_recognizer(
                model,
                self._sample_rate_hz,
            )
            worker = threading.Thread(
                target=self._run,
                name="VoskVoiceSession",
                daemon=True,
            )
            self._worker = worker
        worker.start()

    def submit_audio(self, frame: AudioFrame) -> None:
        if self._cancelled.is_set() or self._finishing.is_set():
            return
        try:
            self._queue.put_nowait(frame)
        except queue.Full as exc:
            self._cancelled.set()
            callbacks = self._callbacks
            if callbacks is not None:
                callbacks.on_error(
                    RuntimeError("Vosk live audio queue reached its configured limit")
                )
            raise RuntimeError("Vosk live audio queue is full") from exc

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult:
        del captured_audio, audio_format
        self._finishing.set()
        self._enqueue_stop()
        self._join_worker()
        if self._cancelled.is_set():
            return ProviderFinalResult()
        with self._lock:
            recognizer = self._recognizer
        if recognizer is None:
            raise RuntimeError("Vosk live session was not started")
        text = _result_text(recognizer.FinalResult())
        if text and (not self._segments or self._segments[-1] != text):
            self._segments.append(text)
            callbacks = self._callbacks
            if callbacks is not None:
                callbacks.on_segment_final(text)
        return ProviderFinalResult(text=" ".join(self._segments).strip())

    def request_cancel(self) -> None:
        self._cancelled.set()

    def cancel(self) -> None:
        self.request_cancel()
        self._drain_queue()
        self._enqueue_stop()
        self._join_worker()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            worker = self._worker
        if (
            worker is not None
            and worker.is_alive()
            and not self._finishing.is_set()
            and not self._cancelled.is_set()
        ):
            self.cancel()
        with self._lock:
            worker = self._worker
            if worker is not None and worker.is_alive():
                raise RuntimeError(
                    "Vosk live worker did not stop cooperatively"
                )
            self._closed = True
            self._recognizer = None
            self._callbacks = None
            self._worker = None

    def _run(self) -> None:
        try:
            while not self._cancelled.is_set():
                frame = self._queue.get()
                if frame is None:
                    return
                with self._lock:
                    recognizer = self._recognizer
                    callbacks = self._callbacks
                if recognizer is None:
                    return
                if recognizer.AcceptWaveform(frame.payload):
                    text = _result_text(recognizer.Result())
                    if text:
                        self._segments.append(text)
                        self._last_partial = ""
                        if callbacks is not None:
                            callbacks.on_segment_final(text)
                else:
                    text = _partial_text(recognizer.PartialResult())
                    if text and text != self._last_partial:
                        self._last_partial = text
                        if callbacks is not None:
                            callbacks.on_partial(text)
        except Exception as exc:
            self._cancelled.set()
            callbacks = self._callbacks
            if callbacks is not None:
                callbacks.on_error(exc)

    def _enqueue_stop(self) -> None:
        try:
            self._queue.put(None, timeout=1.0)
        except queue.Full as exc:
            raise RuntimeError("Could not stop the Vosk live queue") from exc

    def _join_worker(self) -> None:
        worker = self._worker
        if worker is None or worker is threading.current_thread():
            return
        worker.join(timeout=5.0)
        if worker.is_alive():
            raise RuntimeError("Vosk live worker did not stop cooperatively")

    def _drain_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return


def _validated_model_path(request: VoiceSessionRequest) -> Path:
    raw_path = str(request.provider_options.get("model_path") or "").strip()
    if not raw_path:
        raise ValueError("Vosk model_path is required")
    model_path = Path(raw_path).expanduser().resolve(strict=False)
    if not model_path.exists():
        raise ValueError(
            f"Configured Vosk model directory is missing: {model_path}"
        )
    if not model_path.is_dir():
        raise ValueError("Vosk model_path must be a directory")
    layout_issues = find_vosk_model_layout_issues(model_path)
    if layout_issues:
        raise ValueError(
            "Vosk model directory is incomplete; missing: "
            + ", ".join(layout_issues)
        )
    return model_path


def _iter_captured_audio(
    captured_audio: bytes | BinaryIO | None,
    chunk_bytes: int,
) -> Iterator[bytes]:
    if captured_audio is None:
        return
    read = getattr(captured_audio, "read", None)
    if callable(read):
        seek = getattr(captured_audio, "seek", None)
        if not callable(seek):
            raise TypeError("Captured audio stream must be seekable")
        seek(0)
        while True:
            chunk = read(chunk_bytes)
            if not chunk:
                return
            yield bytes(chunk)
        return
    audio = bytes(captured_audio)
    for offset in range(0, len(audio), chunk_bytes):
        yield audio[offset : offset + chunk_bytes]


def _result_text(payload: str) -> str:
    try:
        value = json.loads(payload)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Vosk returned invalid JSON") from exc
    return str(value.get("text") or "").strip()


def _partial_text(payload: str) -> str:
    try:
        value = json.loads(payload)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Vosk returned invalid partial JSON") from exc
    return str(value.get("partial") or "").strip()


__all__ = ["VoskProviderFactory"]
