"""Infrastructure ports consumed by :mod:`voice_control.session.service`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO, Callable, Protocol, runtime_checkable

from .contracts import (
    AudioFormat,
    AudioFrame,
    DiagnosticNotice,
    VoiceCapabilityDescriptor,
    VoiceSessionMode,
    VoiceSessionRequest,
)


@dataclass(frozen=True, slots=True)
class ProviderCallbacks:
    on_partial: Callable[[str], None]
    on_stable: Callable[[str], None]
    on_segment_final: Callable[[str], None]
    on_error: Callable[[Exception | str], None]


@dataclass(frozen=True, slots=True)
class ProviderFinalResult:
    text: str = ""


@runtime_checkable
class AudioCaptureSession(Protocol):
    def start(
        self,
        on_audio: Callable[[bytes], None],
        on_error: Callable[[Exception | str], None],
    ) -> None: ...

    def stop(self) -> None: ...

    def pause(self) -> bool: ...

    def resume(self) -> bool: ...

    def cancel(self) -> None: ...

    def close(self) -> None: ...


@runtime_checkable
class AudioCaptureFactory(Protocol):
    def create(
        self,
        *,
        session_id: str,
        audio_format: AudioFormat,
        device_id: str | None,
    ) -> AudioCaptureSession: ...

    def close(self) -> None: ...


@runtime_checkable
class DiagnosticSink(Protocol):
    def emit(self, notice: DiagnosticNotice) -> None: ...


@runtime_checkable
class VoiceProviderSession(Protocol):
    def start(self, callbacks: ProviderCallbacks) -> None: ...

    def submit_audio(self, frame: AudioFrame) -> None: ...

    def finish_input(
        self,
        *,
        captured_audio: bytes | BinaryIO | None,
        audio_format: AudioFormat,
    ) -> ProviderFinalResult: ...

    def cancel(self) -> None: ...

    def close(self) -> None: ...


@runtime_checkable
class VoiceProviderFactory(Protocol):
    provider_id: str
    capability_descriptors: tuple[VoiceCapabilityDescriptor, ...]

    def supports_mode(self, mode: VoiceSessionMode) -> bool: ...

    def create(self, request: VoiceSessionRequest) -> VoiceProviderSession: ...

    def close(self) -> None: ...


__all__ = [
    "AudioCaptureFactory",
    "AudioCaptureSession",
    "DiagnosticSink",
    "ProviderCallbacks",
    "ProviderFinalResult",
    "VoiceProviderFactory",
    "VoiceProviderSession",
]
