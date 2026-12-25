"""Owner-private immutable contracts for a frozen CV execution trace."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

CV_RUNTIME_TRACE_SCHEMA_VERSION = "screph.cv.runtime-trace-snapshot.v1"
MAX_TRACE_STAGES = 256
MAX_TRACE_IMAGE_BYTES = 64 * 1024 * 1024
MAX_TRACE_TOTAL_IMAGE_BYTES = 256 * 1024 * 1024


class CvRuntimeTraceError(ValueError):
    """A execution trace cannot be projected without changing its meaning."""


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CvRuntimeTraceError(f"{field_name} must be a non-empty string")
    return value.strip()


def _optional_text(value: object | None, field_name: str) -> str:
    if value is None or value == "":
        return ""
    return _required_text(value, field_name)


def _portable(value: object, field_name: str, *, depth: int = 0) -> object:
    if depth > 12:
        raise CvRuntimeTraceError(f"{field_name} exceeds the nesting limit")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            raise CvRuntimeTraceError(f"{field_name} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise CvRuntimeTraceError(f"{field_name} mapping keys must be strings")
        return MappingProxyType(
            {
                key: _portable(item, f"{field_name}.{key}", depth=depth + 1)
                for key, item in value.items()
            }
        )
    if isinstance(value, (tuple, list)):
        return tuple(
            _portable(item, f"{field_name}[{index}]", depth=depth + 1)
            for index, item in enumerate(value)
        )
    item = getattr(value, "item", None)
    if callable(item):
        try:
            scalar = item()
        except Exception as exc:
            raise CvRuntimeTraceError(
                f"{field_name} contains unsupported {type(value).__name__}"
            ) from exc
        if scalar is not value:
            return _portable(scalar, field_name, depth=depth + 1)
    raise CvRuntimeTraceError(
        f"{field_name} contains unsupported {type(value).__name__}"
    )


def portable_mapping(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CvRuntimeTraceError(f"{field_name} must be a mapping")
    portable = _portable(value, field_name)
    if not isinstance(portable, Mapping):
        raise CvRuntimeTraceError(f"{field_name} must remain a mapping")
    return portable


def portable_document(value: object, field_name: str) -> object:
    """Return a deeply immutable JSON-shaped value or reject it explicitly."""

    return _portable(value, field_name)


@dataclass(frozen=True, slots=True)
class CvTraceImage:
    width: int
    height: int
    stride: int
    pixels: bytes
    pixel_format: str = "bgra8"

    def __post_init__(self) -> None:
        for field_name in ("width", "height", "stride"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise CvRuntimeTraceError(f"{field_name} must be a positive integer")
        if self.stride < self.width * 4:
            raise CvRuntimeTraceError("trace image stride is smaller than bgra8 width")
        if self.pixel_format != "bgra8":
            raise CvRuntimeTraceError("trace image pixel_format must be bgra8")
        owned = bytes(self.pixels)
        if len(owned) != self.stride * self.height:
            raise CvRuntimeTraceError(
                "trace image byte length does not match height and stride"
            )
        if len(owned) > MAX_TRACE_IMAGE_BYTES:
            raise CvRuntimeTraceError("one trace image exceeds the bounded limit")
        object.__setattr__(self, "pixels", owned)

    @property
    def content_digest(self) -> str:
        return "sha256:" + hashlib.sha256(self.pixels).hexdigest()


@dataclass(frozen=True, slots=True)
class CvTracePortPayload:
    direction: str
    port_key: str
    label: str
    kind: str
    available: bool
    summary: str = ""
    debug: Mapping[str, Any] = field(default_factory=dict)
    table: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        direction = _required_text(self.direction, "direction")
        if direction not in {"input", "output"}:
            raise CvRuntimeTraceError("payload direction must be input or output")
        for field_name in ("port_key", "label", "kind"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        if not isinstance(self.available, bool):
            raise CvRuntimeTraceError("payload available must be boolean")
        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "summary", str(self.summary or "").strip())
        object.__setattr__(
            self,
            "debug",
            portable_mapping(self.debug, "debug"),
        )
        object.__setattr__(
            self,
            "table",
            portable_mapping(self.table, "table"),
        )


@dataclass(frozen=True, slots=True)
class CvTraceStage:
    stage_id: str
    stage_type: str
    title: str
    order: int
    status: str
    execution_ms: float | None
    mask_coverage: float | None
    image: CvTraceImage | None
    payloads: tuple[CvTracePortPayload, ...] = ()
    warnings: tuple[str, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "stage_id",
            _required_text(self.stage_id, "stage_id"),
        )
        object.__setattr__(
            self,
            "stage_type",
            _required_text(self.stage_type, "stage_type"),
        )
        object.__setattr__(self, "title", _required_text(self.title, "title"))
        if isinstance(self.order, bool) or not isinstance(self.order, int) or self.order < 0:
            raise CvRuntimeTraceError("stage order must be a non-negative integer")
        object.__setattr__(self, "status", _optional_text(self.status, "status"))
        for field_name in ("execution_ms", "mask_coverage"):
            value = getattr(self, field_name)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise CvRuntimeTraceError(f"{field_name} must be numeric")
                normalized = float(value)
                if normalized != normalized or normalized in {
                    float("inf"),
                    float("-inf"),
                }:
                    raise CvRuntimeTraceError(f"{field_name} must be finite")
                if normalized < 0.0:
                    raise CvRuntimeTraceError(f"{field_name} must be non-negative")
                if field_name == "mask_coverage" and normalized > 1.0:
                    raise CvRuntimeTraceError("mask_coverage must be in 0..1")
                object.__setattr__(self, field_name, normalized)
        if self.image is not None and not isinstance(self.image, CvTraceImage):
            raise CvRuntimeTraceError("stage image must be a CvTraceImage")
        payloads = tuple(self.payloads)
        if any(not isinstance(payload, CvTracePortPayload) for payload in payloads):
            raise CvRuntimeTraceError("stage payloads contain an invalid value")
        payload_ids = [(item.direction, item.port_key) for item in payloads]
        if len(payload_ids) != len(set(payload_ids)):
            raise CvRuntimeTraceError("stage payload port identities are duplicated")
        warnings = tuple(
            _required_text(warning, "warning") for warning in self.warnings
        )
        object.__setattr__(self, "payloads", payloads)
        object.__setattr__(self, "warnings", warnings)
        object.__setattr__(
            self,
            "details",
            portable_mapping(self.details, "details"),
        )


@dataclass(frozen=True, slots=True)
class CvRuntimeTraceSnapshot:
    trace_id: str
    trace_revision: str
    runtime_kind: str
    stages: tuple[CvTraceStage, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = CV_RUNTIME_TRACE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for field_name in ("trace_id", "trace_revision", "schema_version"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        runtime_kind = _required_text(self.runtime_kind, "runtime_kind")
        if runtime_kind not in {"linear", "graph"}:
            raise CvRuntimeTraceError("runtime_kind must be linear or graph")
        stages = tuple(self.stages)
        if not stages:
            raise CvRuntimeTraceError("execution trace must contain at least one stage")
        if len(stages) > MAX_TRACE_STAGES:
            raise CvRuntimeTraceError("execution trace exceeds the stage limit")
        stage_ids = [stage.stage_id for stage in stages]
        if len(stage_ids) != len(set(stage_ids)):
            raise CvRuntimeTraceError("execution trace contains duplicate stage_id")
        total_image_bytes = sum(
            len(stage.image.pixels) for stage in stages if stage.image is not None
        )
        if total_image_bytes > MAX_TRACE_TOTAL_IMAGE_BYTES:
            raise CvRuntimeTraceError("execution trace images exceed the bounded limit")
        object.__setattr__(self, "runtime_kind", runtime_kind)
        object.__setattr__(self, "stages", stages)
        object.__setattr__(
            self,
            "metadata",
            portable_mapping(self.metadata, "metadata"),
        )

    @property
    def total_image_bytes(self) -> int:
        return sum(
            len(stage.image.pixels) for stage in self.stages if stage.image is not None
        )


__all__ = [
    "CV_RUNTIME_TRACE_SCHEMA_VERSION",
    "MAX_TRACE_IMAGE_BYTES",
    "MAX_TRACE_STAGES",
    "MAX_TRACE_TOTAL_IMAGE_BYTES",
    "CvRuntimeTraceError",
    "CvRuntimeTraceSnapshot",
    "CvTraceImage",
    "CvTracePortPayload",
    "CvTraceStage",
    "portable_document",
    "portable_mapping",
]
