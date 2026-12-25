"""PyAudio microphone adapter with explicit device and audio format."""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Callable

from ..contracts import AudioFormat

logger = logging.getLogger(__name__)


class PyAudioCaptureFactory:
    def __init__(
        self,
        *,
        chunk_frames: int = 1024,
        stop_timeout_seconds: float = 3.0,
    ) -> None:
        if chunk_frames <= 0:
            raise ValueError("chunk_frames must be positive")
        if stop_timeout_seconds <= 0:
            raise ValueError("stop_timeout_seconds must be positive")
        self._chunk_frames = int(chunk_frames)
        self._stop_timeout_seconds = float(stop_timeout_seconds)
        self._lock = threading.RLock()
        self._instance = None
        self._active_session_ids: set[str] = set()
        self._closed = False

    def create(
        self,
        *,
        session_id: str,
        audio_format: AudioFormat,
        device_id: str | None,
    ) -> "PyAudioCaptureSession":
        with self._lock:
            if self._closed:
                raise RuntimeError("PyAudio capture factory is closed")
        return PyAudioCaptureSession(
            factory=self,
            session_id=session_id,
            audio_format=audio_format,
            device_id=device_id,
            chunk_frames=self._chunk_frames,
            stop_timeout_seconds=self._stop_timeout_seconds,
        )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._active_session_ids:
                raise RuntimeError(
                    "PyAudio capture factory still has active sessions"
                )
            self._closed = True
            instance = self._instance
        try:
            if instance is not None:
                instance.terminate()
        except Exception:
            with self._lock:
                self._closed = False
            raise
        else:
            with self._lock:
                if self._instance is instance:
                    self._instance = None

    def _acquire_instance(self, session_id: str):
        pyaudio = importlib.import_module("pyaudio")
        with self._lock:
            if self._closed:
                raise RuntimeError("PyAudio capture factory is closed")
            if session_id in self._active_session_ids:
                raise RuntimeError(
                    "PyAudio capture session already owns the shared backend"
                )
            if self._instance is None:
                self._instance = pyaudio.PyAudio()
            self._active_session_ids.add(session_id)
            return self._instance, pyaudio

    def _release_instance(self, session_id: str) -> None:
        with self._lock:
            self._active_session_ids.discard(session_id)


class PyAudioCaptureSession:
    def __init__(
        self,
        *,
        factory: PyAudioCaptureFactory,
        session_id: str,
        audio_format: AudioFormat,
        device_id: str | None,
        chunk_frames: int,
        stop_timeout_seconds: float,
    ) -> None:
        self._factory = factory
        self._session_id = session_id
        self._audio_format = audio_format
        self._device_id = device_id
        self._chunk_frames = chunk_frames
        self._stop_timeout_seconds = stop_timeout_seconds
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._pyaudio_instance = None
        self._stream = None
        self._stream_callback = None
        self._on_audio: Callable[[bytes], None] | None = None
        self._on_error: Callable[[Exception | str], None] | None = None
        self._started = False
        self._paused = False
        self._closed = False

    def start(
        self,
        on_audio: Callable[[bytes], None],
        on_error: Callable[[Exception | str], None],
    ) -> None:
        if not callable(on_audio) or not callable(on_error):
            raise TypeError("Audio callbacks must be callable")
        if self._audio_format.encoding != "pcm_s16le":
            raise ValueError("PyAudio adapter supports only pcm_s16le")
        with self._lock:
            if self._closed:
                raise RuntimeError("Audio capture session is closed")
            if self._started or self._pyaudio_instance is not None:
                raise RuntimeError("Audio capture session is already started")
            self._on_audio = on_audio
            self._on_error = on_error
            self._stop_event.clear()
            self._paused = False

        instance = None
        stream = None
        try:
            instance, pyaudio = self._factory._acquire_instance(
                self._session_id
            )
            with self._lock:
                self._pyaudio_instance = instance
            device_index = _parse_device_id(self._device_id)
            if device_index is not None:
                device_info = instance.get_device_info_by_index(device_index)
                if int(device_info.get("maxInputChannels", 0)) < (
                    self._audio_format.channels
                ):
                    raise ValueError(
                        "Selected audio device does not provide the requested channels"
                    )
            open_kwargs = {
                "format": pyaudio.paInt16,
                "channels": self._audio_format.channels,
                "rate": self._audio_format.sample_rate_hz,
                "input": True,
                "frames_per_buffer": self._chunk_frames,
                "start": False,
            }
            if device_index is not None:
                open_kwargs["input_device_index"] = device_index
            stream_callback = (
                lambda in_data, frame_count, time_info, status_flags: (
                    self._on_stream_audio(
                        in_data,
                        pyaudio=pyaudio,
                    )
                )
            )
            open_kwargs["stream_callback"] = stream_callback
            stream = instance.open(**open_kwargs)
            with self._lock:
                self._stream = stream
                self._stream_callback = stream_callback
            stream.start_stream()
            with self._lock:
                self._started = True
                self._paused = False
        except Exception:
            try:
                self.close()
            except Exception:
                logger.warning(
                    "Audio capture start cleanup failed: session_id=%s",
                    self._session_id,
                    exc_info=True,
                )
            raise

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            self._stop_event.set()
            stream = self._stream
            self._paused = False
        if stream is not None:
            try:
                if stream.is_active():
                    stream.stop_stream()
            except Exception:
                pass
        with self._lock:
            self._started = False

    def pause(self) -> bool:
        """Pause microphone delivery without closing the reusable stream."""

        with self._lock:
            if self._closed or not self._started or self._stop_event.is_set():
                return False
            if self._paused:
                return True
            stream = self._stream
        if stream is None:
            return False
        if stream.is_active():
            stream.stop_stream()
        with self._lock:
            if not self._started or self._stop_event.is_set():
                return False
            self._paused = True
        return True

    def resume(self) -> bool:
        """Resume a paused microphone stream in the same capture session."""

        with self._lock:
            if self._closed or not self._started or self._stop_event.is_set():
                return False
            if not self._paused:
                return True
            stream = self._stream
            self._paused = False
        if stream is None:
            with self._lock:
                self._paused = True
            return False
        try:
            if not stream.is_active():
                stream.start_stream()
        except Exception:
            with self._lock:
                self._paused = True
            raise
        with self._lock:
            if not self._started or self._stop_event.is_set():
                return False
        return True

    def cancel(self) -> None:
        self.stop()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._stop_event.set()
            stream = self._stream
            instance = self._pyaudio_instance
            self._paused = False

        close_errors: list[Exception] = []
        stream_closed = stream is None
        if stream is not None:
            try:
                if stream.is_active():
                    stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception as exc:
                close_errors.append(exc)
            else:
                stream_closed = True

        instance_released = instance is None
        if stream_closed and instance is not None:
            self._factory._release_instance(self._session_id)
            instance_released = True

        with self._lock:
            if stream_closed and self._stream is stream:
                self._stream = None
            if instance_released and self._pyaudio_instance is instance:
                self._pyaudio_instance = None
            if stream_closed:
                self._stream_callback = None
                self._started = False
                self._paused = False
            self._closed = (
                self._stream is None
                and self._pyaudio_instance is None
            )
            if self._closed:
                self._on_audio = None
                self._on_error = None

        if close_errors:
            raise close_errors[0]

    def _on_stream_audio(self, payload: bytes, *, pyaudio):
        if self._stop_event.is_set():
            return None, pyaudio.paComplete
        with self._lock:
            callback = self._on_audio
            error_callback = self._on_error
            paused = self._paused
        if paused:
            return None, pyaudio.paContinue
        if callback is None:
            return None, pyaudio.paComplete
        try:
            if payload:
                callback(bytes(payload))
        except Exception as exc:
            self._stop_event.set()
            if error_callback is not None:
                try:
                    error_callback(exc)
                except Exception:
                    pass
            return None, pyaudio.paAbort
        return None, pyaudio.paContinue


def _parse_device_id(device_id: str | None) -> int | None:
    if device_id is None:
        return None
    normalized = str(device_id).strip().lower()
    if not normalized:
        return None
    if normalized.startswith("pyaudio:"):
        normalized = normalized.split(":", 1)[1]
    try:
        value = int(normalized)
    except ValueError as exc:
        raise ValueError(
            "PyAudio device_id must be an integer or 'pyaudio:<integer>'"
        ) from exc
    if value < 0:
        raise ValueError("PyAudio device index must not be negative")
    return value


__all__ = ["PyAudioCaptureFactory", "PyAudioCaptureSession"]
