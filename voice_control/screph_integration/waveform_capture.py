"""Screph capture decorator for the historical PCM waveform tail."""

from __future__ import annotations

from collections import deque
import threading
from typing import Callable

from voice_control.session.adapters.pyaudio_capture import PyAudioCaptureFactory
from voice_control.session.contracts import AudioFormat


class PcmWaveformBuffer:
    """Thread-safe bounded PCM tail consumed by ``WaveformSpectrumWidget``."""

    def __init__(
        self,
        *,
        audio_format: AudioFormat,
        capacity_frames: int,
    ) -> None:
        if capacity_frames <= 0:
            raise ValueError("capacity_frames must be positive")
        self.sample_rate = audio_format.sample_rate_hz
        self.channels = audio_format.channels
        self.sample_width = audio_format.sample_width_bytes
        self._capacity_bytes = int(
            capacity_frames * audio_format.frame_size_bytes
        )
        self._chunks: deque[bytes] = deque()
        self._size_bytes = 0
        self._lock = threading.RLock()

    def add_bytes(self, payload: bytes) -> None:
        data = bytes(payload)
        if not data:
            return
        with self._lock:
            if len(data) >= self._capacity_bytes:
                self._chunks.clear()
                tail = data[-self._capacity_bytes :]
                self._chunks.append(tail)
                self._size_bytes = len(tail)
                return
            self._chunks.append(data)
            self._size_bytes += len(data)
            overflow = self._size_bytes - self._capacity_bytes
            while overflow > 0 and self._chunks:
                first = self._chunks[0]
                if len(first) <= overflow:
                    self._chunks.popleft()
                    self._size_bytes -= len(first)
                    overflow = self._size_bytes - self._capacity_bytes
                    continue
                self._chunks[0] = first[overflow:]
                self._size_bytes -= overflow
                overflow = 0

    def get_tail_bytes(self, max_bytes: int) -> bytes:
        requested = min(max(0, int(max_bytes)), self._capacity_bytes)
        if requested <= 0:
            return b""
        with self._lock:
            remaining = requested
            parts: list[bytes] = []
            for chunk in reversed(self._chunks):
                if remaining <= 0:
                    break
                if len(chunk) <= remaining:
                    parts.append(chunk)
                    remaining -= len(chunk)
                else:
                    parts.append(chunk[-remaining:])
                    remaining = 0
            parts.reverse()
            return b"".join(parts)

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._size_bytes = 0


class WaveformCaptureSession:
    """Mirror microphone PCM into a bounded UI-only observation buffer."""

    def __init__(
        self,
        *,
        delegate,
        waveform_buffer: PcmWaveformBuffer,
        release_callback: Callable[[PcmWaveformBuffer], None],
    ) -> None:
        self._delegate = delegate
        self.waveform_buffer = waveform_buffer
        self._release_callback = release_callback

    def start(self, on_audio, on_error) -> None:
        def forward_audio(payload: bytes) -> None:
            self.waveform_buffer.add_bytes(payload)
            on_audio(payload)

        self._delegate.start(forward_audio, on_error)

    def stop(self) -> None:
        self._delegate.stop()

    def pause(self) -> bool:
        return bool(self._delegate.pause())

    def resume(self) -> bool:
        return bool(self._delegate.resume())

    def cancel(self) -> None:
        self._delegate.cancel()

    def close(self) -> None:
        self._delegate.close()
        self.waveform_buffer.clear()
        self._release_callback(self.waveform_buffer)


class WaveformCaptureFactory:
    """Decorate PyAudio capture with a six-chunk historical waveform tail."""

    def __init__(
        self,
        *,
        backend=None,
        chunk_frames: int = 1024,
        tail_chunks: int = 6,
    ) -> None:
        if chunk_frames <= 0 or tail_chunks <= 0:
            raise ValueError("waveform chunk sizes must be positive")
        self._backend = backend or PyAudioCaptureFactory(
            chunk_frames=chunk_frames
        )
        self._capacity_frames = int(chunk_frames * tail_chunks)
        self._buffers: dict[str, PcmWaveformBuffer] = {}
        self._lock = threading.RLock()

    def create(
        self,
        *,
        session_id: str,
        audio_format: AudioFormat,
        device_id: str | None,
    ) -> WaveformCaptureSession:
        delegate = self._backend.create(
            session_id=session_id,
            audio_format=audio_format,
            device_id=device_id,
        )
        waveform_buffer = PcmWaveformBuffer(
            audio_format=audio_format,
            capacity_frames=self._capacity_frames,
        )
        with self._lock:
            self._buffers[session_id] = waveform_buffer
        return WaveformCaptureSession(
            delegate=delegate,
            waveform_buffer=waveform_buffer,
            release_callback=lambda expected: self._release_buffer(
                session_id,
                expected,
            ),
        )

    def get_waveform_buffer(
        self,
        session_id: str,
    ) -> PcmWaveformBuffer | None:
        with self._lock:
            return self._buffers.get(str(session_id))

    def close(self) -> None:
        self._backend.close()
        with self._lock:
            buffers = tuple(self._buffers.values())
            self._buffers.clear()
        for waveform_buffer in buffers:
            waveform_buffer.clear()

    def _release_buffer(
        self,
        session_id: str,
        expected: PcmWaveformBuffer,
    ) -> None:
        with self._lock:
            if self._buffers.get(session_id) is expected:
                self._buffers.pop(session_id, None)


__all__ = [
    "PcmWaveformBuffer",
    "WaveformCaptureFactory",
    "WaveformCaptureSession",
]
