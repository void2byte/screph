"""Qt-free contracts for a single voice recognition session."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePath
from types import MappingProxyType
from typing import Any, Mapping, TypeAlias


DEFAULT_MAX_TRANSCRIPT_CHARS = 256 * 1024
DEFAULT_PARTIAL_EVENT_MIN_INTERVAL_SECONDS = 0.05


def _freeze_provider_option(value: Any, *, path: str) -> Any:
    """Return a recursively immutable provider option value."""

    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, nested_value in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} keys must be strings")
            frozen[key] = _freeze_provider_option(
                nested_value,
                path=f"{path}.{key}",
            )
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(
            _freeze_provider_option(item, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        )
    if isinstance(value, (set, frozenset)):
        return frozenset(
            _freeze_provider_option(item, path=f"{path}[]")
            for item in value
        )
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if value is None or isinstance(
        value,
        (bool, int, float, str, bytes, Enum, PurePath),
    ):
        return value
    raise TypeError(
        f"{path} must contain immutable scalar or container values, "
        f"not {type(value).__name__}"
    )


def _freeze_provider_options(
    options: Mapping[str, Any] | None,
) -> Mapping[str, Any]:
    if options is None:
        return MappingProxyType({})
    if not isinstance(options, Mapping):
        raise TypeError("provider_options must be a mapping")
    return _freeze_provider_option(options, path="provider_options")


class VoiceSessionMode(str, Enum):
    BATCH = "batch"
    LIVE = "live"


class VoiceSessionState(str, Enum):
    CREATED = "created"
    STARTING = "starting"
    LISTENING = "listening"
    FINISHING = "finishing"
    DRAINING = "draining"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    COMPLETED_EMPTY = "completed_empty"
    CANCELLED = "cancelled"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self in {
            VoiceSessionState.COMPLETED,
            VoiceSessionState.COMPLETED_EMPTY,
            VoiceSessionState.CANCELLED,
            VoiceSessionState.FAILED,
        }


class VoiceTerminalStatus(str, Enum):
    COMPLETED = "completed"
    COMPLETED_EMPTY = "completed_empty"
    CANCELLED = "cancelled"
    FAILED = "failed"


class VoiceFailureCode(str, Enum):
    SERVICE_CLOSED = "service_closed"
    MICROPHONE_BUSY = "microphone_busy"
    UNSUPPORTED_PROVIDER = "unsupported_provider"
    UNSUPPORTED_MODE = "unsupported_mode"
    INVALID_REQUEST = "invalid_request"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_START_FAILED = "provider_start_failed"
    CAPTURE_START_FAILED = "capture_start_failed"
    AUDIO_BUFFER_LIMIT = "audio_buffer_limit"
    CAPTURE_FAILED = "capture_failed"
    RECOGNITION_FAILED = "recognition_failed"
    TRANSCRIPT_LIMIT = "transcript_limit"
    RESOURCE_CLEANUP_FAILED = "resource_cleanup_failed"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True, slots=True)
class VoiceFailure:
    code: VoiceFailureCode
    message: str
    retryable: bool = False

    def __post_init__(self) -> None:
        if not str(self.message or "").strip():
            raise ValueError("VoiceFailure.message must not be empty")


@dataclass(frozen=True, slots=True)
class AudioFormat:
    encoding: str = "pcm_s16le"
    sample_rate_hz: int = 16_000
    channels: int = 1
    sample_width_bytes: int = 2

    def __post_init__(self) -> None:
        if self.encoding != "pcm_s16le":
            raise ValueError(f"Unsupported audio encoding: {self.encoding}")
        if self.sample_rate_hz <= 0:
            raise ValueError("sample_rate_hz must be positive")
        if self.channels <= 0:
            raise ValueError("channels must be positive")
        if self.sample_width_bytes != 2:
            raise ValueError("pcm_s16le requires sample_width_bytes=2")

    @property
    def frame_size_bytes(self) -> int:
        return self.channels * self.sample_width_bytes

    @property
    def bytes_per_second(self) -> int:
        return self.sample_rate_hz * self.frame_size_bytes


@dataclass(frozen=True, slots=True)
class VoiceCapabilityDescriptor:
    """Static provider metadata; inspecting it must not construct a provider."""

    capability_id: str
    provider_id: str
    mode: VoiceSessionMode
    transport: str
    supports_interim: bool
    default_audio_format: AudioFormat
    sample_rate_configurable: bool = False
    requires_runtime_dependency: bool = True
    requires_model_asset: bool = False
    requires_credentials: bool = False
    maturity: str = "experimental"

    def __post_init__(self) -> None:
        capability_id = str(self.capability_id or "").strip().lower()
        provider_id = str(self.provider_id or "").strip().lower()
        transport = str(self.transport or "").strip().lower()
        maturity = str(self.maturity or "").strip().lower()
        mode = (
            self.mode
            if isinstance(self.mode, VoiceSessionMode)
            else VoiceSessionMode(str(self.mode))
        )
        if not capability_id:
            raise ValueError("capability_id must not be empty")
        if not provider_id:
            raise ValueError("provider_id must not be empty")
        if transport not in {"local", "cloud"}:
            raise ValueError(f"Unsupported voice transport: {transport}")
        if maturity not in {
            "experimental",
            "qualified",
            "stable",
            "disabled",
        }:
            raise ValueError(f"Unsupported voice capability maturity: {maturity}")
        if not isinstance(self.default_audio_format, AudioFormat):
            raise TypeError("default_audio_format must be AudioFormat")
        for field_name in (
            "supports_interim",
            "sample_rate_configurable",
            "requires_runtime_dependency",
            "requires_model_asset",
            "requires_credentials",
        ):
            if not isinstance(getattr(self, field_name), bool):
                raise TypeError(f"{field_name} must be bool")
        object.__setattr__(self, "capability_id", capability_id)
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "transport", transport)
        object.__setattr__(self, "maturity", maturity)


@dataclass(frozen=True, slots=True)
class VoiceCapabilityReadiness:
    """Passive host evidence for one static capability descriptor."""

    capability_id: str
    available: bool
    code: str
    reason: str = ""
    stale: bool = False

    def __post_init__(self) -> None:
        capability_id = str(self.capability_id or "").strip().lower()
        code = str(self.code or "").strip().lower()
        reason = str(self.reason or "").strip()
        if not capability_id:
            raise ValueError("capability_id must not be empty")
        if not code:
            raise ValueError("Voice capability readiness requires a code")
        if not isinstance(self.available, bool):
            raise TypeError("Voice capability readiness available must be bool")
        if not isinstance(self.stale, bool):
            raise TypeError("Voice capability readiness stale must be bool")
        if not self.available and not reason:
            raise ValueError("Unavailable voice capability requires a reason")
        object.__setattr__(self, "capability_id", capability_id)
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "reason", reason)

    def to_selection_entry(self) -> dict[str, object]:
        return {
            "available": bool(self.available),
            "code": self.code,
            "reason": self.reason,
            "stale": bool(self.stale),
        }


@dataclass(frozen=True, slots=True)
class DiagnosticNotice:
    """Privacy-safe out-of-band lifecycle diagnostic.

    Notices intentionally do not contain transcript text, exception messages,
    provider options, paths or secrets and are not part of the consumer event
    sequence.
    """

    code: str
    session_id: str
    provider_id: str
    mode: VoiceSessionMode
    state: VoiceSessionState
    phase: str
    occurred_at: float

    def __post_init__(self) -> None:
        code = str(self.code or "").strip().lower()
        session_id = str(self.session_id or "").strip()
        provider_id = str(self.provider_id or "").strip().lower()
        phase = str(self.phase or "").strip().lower()
        mode = (
            self.mode
            if isinstance(self.mode, VoiceSessionMode)
            else VoiceSessionMode(str(self.mode))
        )
        state = (
            self.state
            if isinstance(self.state, VoiceSessionState)
            else VoiceSessionState(str(self.state))
        )
        if not code:
            raise ValueError("DiagnosticNotice.code must not be empty")
        if not session_id:
            raise ValueError("DiagnosticNotice.session_id must not be empty")
        if not provider_id:
            raise ValueError("DiagnosticNotice.provider_id must not be empty")
        if not phase:
            raise ValueError("DiagnosticNotice.phase must not be empty")
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "session_id", session_id)
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "phase", phase)
        object.__setattr__(self, "occurred_at", float(self.occurred_at))


@dataclass(frozen=True, slots=True)
class AudioFrame:
    session_id: str
    sequence: int
    offset_frames: int
    payload: bytes
    audio_format: AudioFormat

    def __post_init__(self) -> None:
        if not self.session_id:
            raise ValueError("AudioFrame.session_id must not be empty")
        if self.sequence < 0:
            raise ValueError("AudioFrame.sequence must not be negative")
        if self.offset_frames < 0:
            raise ValueError("AudioFrame.offset_frames must not be negative")
        payload = bytes(self.payload)
        if len(payload) % self.audio_format.frame_size_bytes:
            raise ValueError("Audio frame payload is not sample-aligned")
        object.__setattr__(self, "payload", payload)

    @property
    def frame_count(self) -> int:
        return len(self.payload) // self.audio_format.frame_size_bytes


@dataclass(frozen=True, slots=True)
class VoiceSessionRequest:
    consumer_request_id: str
    provider_id: str
    mode: VoiceSessionMode
    language: str = "ru"
    device_id: str | None = None
    audio_format: AudioFormat = field(default_factory=AudioFormat)
    provider_options: Mapping[str, Any] = field(default_factory=dict)
    max_audio_bytes: int = 16 * 1024 * 1024
    max_transcript_chars: int = DEFAULT_MAX_TRANSCRIPT_CHARS
    partial_event_min_interval_seconds: float = (
        DEFAULT_PARTIAL_EVENT_MIN_INTERVAL_SECONDS
    )

    def __post_init__(self) -> None:
        consumer_request_id = str(self.consumer_request_id or "").strip()
        provider_id = str(self.provider_id or "").strip().lower()
        language = str(self.language or "").strip()
        mode = (
            self.mode
            if isinstance(self.mode, VoiceSessionMode)
            else VoiceSessionMode(str(self.mode))
        )
        if not consumer_request_id:
            raise ValueError("consumer_request_id must not be empty")
        if not provider_id:
            raise ValueError("provider_id must not be empty")
        if not language:
            raise ValueError("language must not be empty")
        if self.max_audio_bytes <= 0:
            raise ValueError("max_audio_bytes must be positive")
        if self.max_transcript_chars <= 0:
            raise ValueError("max_transcript_chars must be positive")
        if self.partial_event_min_interval_seconds < 0:
            raise ValueError(
                "partial_event_min_interval_seconds must not be negative"
            )
        object.__setattr__(self, "consumer_request_id", consumer_request_id)
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "language", language)
        object.__setattr__(self, "mode", mode)
        object.__setattr__(
            self,
            "provider_options",
            _freeze_provider_options(self.provider_options),
        )


@dataclass(frozen=True, slots=True)
class VoiceEventMetadata:
    session_id: str
    consumer_request_id: str
    sequence: int
    occurred_at: float
    provider_id: str
    mode: VoiceSessionMode


@dataclass(frozen=True, slots=True)
class TranscriptSnapshot:
    """One ordered, session-local view of the transcript.

    ``stable_prefix`` contains finalized segments. ``unstable_suffix`` is the
    current provider candidate and is replaced by the next partial/stable
    update for the same ``segment_id``. A segment-final update moves its text
    into ``stable_prefix`` and advances the segment ID.
    """

    revision: int
    segment_id: str
    stable_prefix: str = ""
    unstable_suffix: str = ""
    delta_text: str = ""
    delta_is_stable: bool = False

    def __post_init__(self) -> None:
        if self.revision <= 0:
            raise ValueError("TranscriptSnapshot.revision must be positive")
        segment_id = str(self.segment_id or "").strip()
        if not segment_id:
            raise ValueError("TranscriptSnapshot.segment_id must not be empty")
        object.__setattr__(self, "segment_id", segment_id)
        object.__setattr__(
            self,
            "stable_prefix",
            str(self.stable_prefix or "").strip(),
        )
        object.__setattr__(
            self,
            "unstable_suffix",
            str(self.unstable_suffix or "").strip(),
        )
        object.__setattr__(
            self,
            "delta_text",
            str(self.delta_text or "").strip(),
        )

    @property
    def text(self) -> str:
        return _join_transcript_parts(
            self.stable_prefix,
            self.unstable_suffix,
        )


@dataclass(frozen=True, slots=True)
class SessionStateChanged:
    metadata: VoiceEventMetadata
    state: VoiceSessionState


@dataclass(frozen=True, slots=True)
class SessionReady:
    metadata: VoiceEventMetadata
    audio_format: AudioFormat


@dataclass(frozen=True, slots=True)
class AudioLevel:
    """Normalized level plus a bounded, ephemeral waveform preview.

    The event is excluded from session history, and the preview contains
    normalized, decimated samples rather than the original PCM payload.
    """

    metadata: VoiceEventMetadata
    rms: float
    peak: float
    waveform: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        rms = float(self.rms)
        peak = float(self.peak)
        if not 0.0 <= rms <= peak <= 1.0:
            raise ValueError(
                "AudioLevel requires 0.0 <= rms <= peak <= 1.0"
            )
        waveform = tuple(float(sample) for sample in self.waveform)
        if len(waveform) > 400:
            raise ValueError("AudioLevel waveform is limited to 400 samples")
        if any(not -1.0 <= sample <= 1.0 for sample in waveform):
            raise ValueError(
                "AudioLevel waveform samples must be normalized to [-1.0, 1.0]"
            )
        object.__setattr__(self, "rms", rms)
        object.__setattr__(self, "peak", peak)
        object.__setattr__(self, "waveform", waveform)


@dataclass(frozen=True, slots=True)
class PartialTranscript:
    metadata: VoiceEventMetadata
    snapshot: TranscriptSnapshot

    @property
    def text(self) -> str:
        return self.snapshot.text


@dataclass(frozen=True, slots=True)
class StableTranscript:
    metadata: VoiceEventMetadata
    snapshot: TranscriptSnapshot

    @property
    def text(self) -> str:
        return self.snapshot.text


@dataclass(frozen=True, slots=True)
class SegmentFinal:
    metadata: VoiceEventMetadata
    snapshot: TranscriptSnapshot

    @property
    def text(self) -> str:
        return self.snapshot.text


@dataclass(frozen=True, slots=True)
class RecognitionFinal:
    metadata: VoiceEventMetadata
    snapshot: TranscriptSnapshot

    @property
    def text(self) -> str:
        return self.snapshot.text


@dataclass(frozen=True, slots=True)
class SessionTerminal:
    metadata: VoiceEventMetadata
    status: VoiceTerminalStatus
    final_text: str = ""
    failure: VoiceFailure | None = None
    audio_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.audio_seconds < 0:
            raise ValueError("SessionTerminal.audio_seconds must not be negative")
        if self.status is VoiceTerminalStatus.FAILED and self.failure is None:
            raise ValueError("Failed terminal outcome requires VoiceFailure")
        if self.status is not VoiceTerminalStatus.FAILED and self.failure is not None:
            raise ValueError("Only failed terminal outcome may contain VoiceFailure")


VoiceSessionEvent: TypeAlias = (
    SessionStateChanged
    | SessionReady
    | AudioLevel
    | PartialTranscript
    | StableTranscript
    | SegmentFinal
    | RecognitionFinal
    | SessionTerminal
)


def _join_transcript_parts(stable_prefix: str, unstable_suffix: str) -> str:
    return " ".join(
        part
        for part in (
            str(stable_prefix or "").strip(),
            str(unstable_suffix or "").strip(),
        )
        if part
    )


__all__ = [
    "AudioFormat",
    "AudioFrame",
    "AudioLevel",
    "DEFAULT_MAX_TRANSCRIPT_CHARS",
    "DEFAULT_PARTIAL_EVENT_MIN_INTERVAL_SECONDS",
    "DiagnosticNotice",
    "PartialTranscript",
    "RecognitionFinal",
    "SegmentFinal",
    "SessionReady",
    "SessionStateChanged",
    "SessionTerminal",
    "StableTranscript",
    "TranscriptSnapshot",
    "VoiceCapabilityDescriptor",
    "VoiceCapabilityReadiness",
    "VoiceEventMetadata",
    "VoiceFailure",
    "VoiceFailureCode",
    "VoiceSessionEvent",
    "VoiceSessionMode",
    "VoiceSessionRequest",
    "VoiceSessionState",
    "VoiceTerminalStatus",
]
