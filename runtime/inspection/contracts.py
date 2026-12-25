"""Qt-free contracts for frame identity, channels and presentation payloads.

The module describes owner-published output. It deliberately performs no CV,
ML, capture or rendering work and must remain safe to import in lightweight
control processes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping, TypeAlias

from runtime.portable_values import freeze_portable_mapping

INSPECTION_CONTRACT_VERSION = "1.0"


class RuntimeInspectionError(ValueError):
    """Base error for malformed or unavailable inspection data."""


class InspectionContractError(RuntimeInspectionError):
    """An inspection value object is malformed or inconsistent."""


class UnknownInspectionSessionError(RuntimeInspectionError):
    """The requested inspection session is not registered."""


class UnknownRuntimeChannelError(RuntimeInspectionError):
    """The requested channel is not published by its owner."""


class RuntimeChannelKind(str, Enum):
    BASE_FRAME = "base_frame"
    DERIVED_FRAME = "derived_frame"
    OVERLAY = "overlay"
    MASK = "mask"
    DETECTIONS = "detections"
    CLASSIFICATION = "classification"
    TEXT = "text"
    TABLE = "table"
    METRIC_SERIES = "metric_series"
    ACTION = "action"
    TIMELINE_EVENT = "timeline_event"
    ARTIFACT = "artifact"


class RuntimePayloadDurability(str, Enum):
    EPHEMERAL = "ephemeral"
    ARTIFACT = "artifact"
    INLINE = "inline"


@dataclass(frozen=True, slots=True)
class RuntimeProblemProjection:
    """Declares how one channel exposes navigable diagnostic items."""

    collection_field: str
    code_field: str = "code"
    message_field: str = "message"
    severity_field: str = "severity"
    default_severity: str = "warning"

    def __post_init__(self) -> None:
        for field_name in (
            "collection_field",
            "code_field",
            "message_field",
            "severity_field",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        severity = _required_text(
            self.default_severity,
            "default_severity",
        ).lower()
        if severity not in {"info", "warning", "error"}:
            raise InspectionContractError(
                "default_severity must be info, warning or error"
            )
        object.__setattr__(self, "default_severity", severity)


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InspectionContractError(f"{field_name} must be a non-empty string")
    return value.strip()


def _optional_text(value: object | None, field_name: str) -> str | None:
    if value is None:
        return None
    return _required_text(value, field_name)


def _non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InspectionContractError(
            f"{field_name} must be a non-negative integer"
        )
    return value


def _positive_int(value: object, field_name: str) -> int:
    normalized = _non_negative_int(value, field_name)
    if normalized == 0:
        raise InspectionContractError(f"{field_name} must be positive")
    return normalized


def _mapping_copy(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    return freeze_portable_mapping(value, field_name, error_type=InspectionContractError)


def _utc_datetime(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise InspectionContractError(f"{field_name} must be timezone-aware")
    return value


@dataclass(frozen=True, slots=True)
class FrameReference:
    """Identity shared by a source frame and every result derived from it."""

    session_id: str
    source_id: str
    frame_id: str
    sequence: int
    coordinate_space_revision: str
    captured_at_ns: int | None = None
    media_timestamp_ns: int | None = None
    gap_count: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in (
            "session_id",
            "source_id",
            "frame_id",
            "coordinate_space_revision",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "sequence", _non_negative_int(self.sequence, "sequence")
        )
        for field_name in ("captured_at_ns", "media_timestamp_ns"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(
                    self, field_name, _non_negative_int(value, field_name)
                )
        object.__setattr__(
            self, "gap_count", _non_negative_int(self.gap_count, "gap_count")
        )
        object.__setattr__(
            self, "metadata", _mapping_copy(self.metadata, "metadata")
        )


@dataclass(frozen=True, slots=True)
class RuntimeChannelDescriptor:
    """Stable owner-published description of one inspection channel."""

    channel_id: str
    owner_id: str
    display_name: str
    kind: RuntimeChannelKind
    schema_version: str
    durability: RuntimePayloadDurability
    stage_id: str | None = None
    coordinate_space: str | None = None
    problem_projection: RuntimeProblemProjection | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = INSPECTION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "channel_id",
            "owner_id",
            "display_name",
            "schema_version",
            "contract_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        try:
            kind = RuntimeChannelKind(self.kind)
        except (TypeError, ValueError) as exc:
            raise InspectionContractError(f"unknown channel kind: {self.kind}") from exc
        try:
            durability = RuntimePayloadDurability(self.durability)
        except (TypeError, ValueError) as exc:
            raise InspectionContractError(
                f"unknown payload durability: {self.durability}"
            ) from exc
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "durability", durability)
        object.__setattr__(
            self, "stage_id", _optional_text(self.stage_id, "stage_id")
        )
        object.__setattr__(
            self,
            "coordinate_space",
            _optional_text(self.coordinate_space, "coordinate_space"),
        )
        if self.problem_projection is not None and not isinstance(
            self.problem_projection,
            RuntimeProblemProjection,
        ):
            raise InspectionContractError(
                "problem_projection must be a RuntimeProblemProjection"
            )
        object.__setattr__(
            self, "metadata", _mapping_copy(self.metadata, "metadata")
        )


@dataclass(frozen=True, slots=True)
class EphemeralPayloadHandle:
    """Session-local handle into a bounded runtime payload registry."""

    session_id: str
    channel_id: str
    handle_id: str
    generation: int
    media_type: str
    size_bytes: int
    frame_ref: FrameReference | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        for field_name in ("session_id", "channel_id", "handle_id", "media_type"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "generation", _positive_int(self.generation, "generation")
        )
        object.__setattr__(
            self, "size_bytes", _non_negative_int(self.size_bytes, "size_bytes")
        )
        if self.frame_ref is not None and self.frame_ref.session_id != self.session_id:
            raise InspectionContractError(
                "frame_ref.session_id must match payload session_id"
            )
        object.__setattr__(
            self, "created_at", _utc_datetime(self.created_at, "created_at")
        )


@dataclass(frozen=True, slots=True)
class ArtifactPayloadRef:
    """Immutable reference to payload data owned by a durable domain store."""

    owner_id: str
    artifact_id: str
    artifact_revision: str
    digest: str
    schema_version: str
    media_type: str
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in (
            "owner_id",
            "artifact_id",
            "artifact_revision",
            "digest",
            "schema_version",
            "media_type",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "metadata", _mapping_copy(self.metadata, "metadata")
        )


RuntimePayloadRef: TypeAlias = EphemeralPayloadHandle | ArtifactPayloadRef


@dataclass(frozen=True, slots=True)
class RuntimeChannelSample:
    """One ordered update for one exact session/channel/frame."""

    session_id: str
    channel_id: str
    sequence: int
    frame_ref: FrameReference | None = None
    payload_ref: RuntimePayloadRef | None = None
    inline_payload: Mapping[str, Any] = field(default_factory=dict)
    emitted_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    contract_version: str = INSPECTION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in ("session_id", "channel_id", "contract_version"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self, "sequence", _positive_int(self.sequence, "sequence")
        )
        if self.frame_ref is not None and self.frame_ref.session_id != self.session_id:
            raise InspectionContractError(
                "frame_ref.session_id must match sample session_id"
            )
        if isinstance(self.payload_ref, EphemeralPayloadHandle):
            if (
                self.payload_ref.session_id != self.session_id
                or self.payload_ref.channel_id != self.channel_id
            ):
                raise InspectionContractError(
                    "ephemeral payload must match sample session and channel"
                )
        elif self.payload_ref is not None and not isinstance(
            self.payload_ref, ArtifactPayloadRef
        ):
            raise InspectionContractError("payload_ref has an unsupported type")
        inline = _mapping_copy(self.inline_payload, "inline_payload")
        if self.payload_ref is None and not inline:
            raise InspectionContractError(
                "a channel sample requires payload_ref or non-empty inline_payload"
            )
        object.__setattr__(self, "inline_payload", inline)
        object.__setattr__(
            self, "emitted_at", _utc_datetime(self.emitted_at, "emitted_at")
        )


@dataclass(frozen=True, slots=True)
class RuntimeInspectionSnapshot:
    """Latest bounded presentation state for one runtime session."""

    session_id: str
    revision: int
    channels: tuple[RuntimeChannelDescriptor, ...]
    latest_samples: tuple[RuntimeChannelSample, ...] = ()
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = INSPECTION_CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "session_id", _required_text(self.session_id, "session_id")
        )
        object.__setattr__(
            self, "revision", _non_negative_int(self.revision, "revision")
        )
        channels = tuple(self.channels)
        channel_ids = [channel.channel_id for channel in channels]
        if len(channel_ids) != len(set(channel_ids)):
            raise InspectionContractError("channels contain duplicate channel_id")
        samples = tuple(self.latest_samples)
        described = set(channel_ids)
        seen_samples: set[str] = set()
        for sample in samples:
            if sample.session_id != self.session_id:
                raise InspectionContractError(
                    "latest sample belongs to another inspection session"
                )
            if sample.channel_id not in described:
                raise InspectionContractError(
                    f"sample channel is not described: {sample.channel_id}"
                )
            if sample.channel_id in seen_samples:
                raise InspectionContractError(
                    f"latest_samples contains duplicate channel: {sample.channel_id}"
                )
            seen_samples.add(sample.channel_id)
        object.__setattr__(self, "channels", channels)
        object.__setattr__(self, "latest_samples", samples)
        object.__setattr__(
            self, "diagnostics", _mapping_copy(self.diagnostics, "diagnostics")
        )
        object.__setattr__(
            self,
            "contract_version",
            _required_text(self.contract_version, "contract_version"),
        )


__all__ = [
    "INSPECTION_CONTRACT_VERSION",
    "ArtifactPayloadRef",
    "EphemeralPayloadHandle",
    "InspectionContractError",
    "RuntimeChannelDescriptor",
    "RuntimeChannelKind",
    "RuntimeChannelSample",
    "FrameReference",
    "RuntimeInspectionError",
    "RuntimeInspectionSnapshot",
    "RuntimePayloadDurability",
    "RuntimePayloadRef",
    "RuntimeProblemProjection",
    "UnknownInspectionSessionError",
    "UnknownRuntimeChannelError",
]
