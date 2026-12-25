"""Qt-free contracts for persistent promoted-model inference sessions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

from runtime.inspection import FrameReference
from runtime.portable_values import freeze_portable_mapping, portable_to_document
from runtime.sources import SourceFrame

STREAMING_INFERENCE_PROTOCOL_VERSION = "1.0"
IMAGE_MODEL_RUNTIME_CONFIG_VERSION = "screph.image-model-runtime-config.v1"
MODEL_FRAME_PREDICTION_VERSION = "screph.model-frame-prediction.v1"

SUPPORTED_MODEL_TASKS = frozenset(
    {
        "classification.single_label.v1",
        "detection.axis_aligned_boxes.v1",
        "segmentation.instance_masks.v1",
    }
)
SUPPORTED_RUNTIME_DEVICES = frozenset({"cpu", "cuda"})


class StreamingInferenceError(RuntimeError):
    """Base error for persistent inference lifecycle and transport."""


class StreamingInferenceContractError(StreamingInferenceError, ValueError):
    """A runtime configuration, command or result is malformed."""


class StreamingInferenceWorkerError(StreamingInferenceError):
    """The contained worker failed, exited or violated its protocol."""

    def __init__(self, message: str, *, code: str = "streaming_worker_failed"):
        super().__init__(message)
        self.code = code


class StreamingInferenceCancelledError(StreamingInferenceWorkerError):
    """An explicit stop interrupted a command; it is not cleanup evidence."""

    def __init__(self):
        super().__init__("streaming inference was cancelled", code="streaming_cancelled")


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StreamingInferenceContractError(
            f"{field_name} must be a non-empty string"
        )
    return value.strip()


def _digest(value: object, field_name: str) -> str:
    normalized = _required_text(value, field_name)
    if (
        len(normalized) != 71
        or not normalized.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in normalized[7:])
    ):
        raise StreamingInferenceContractError(
            f"{field_name} must be a lowercase sha256 digest"
        )
    return normalized


def _json_mapping(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    return freeze_portable_mapping(value, field_name, error_type=StreamingInferenceContractError)


@dataclass(frozen=True, slots=True)
class ImageModelRuntimeConfig:
    """Exact candidate/promoted-model identity and execution profile."""

    artifact_root: str
    model_manifest_ref: str
    model_manifest_digest: str
    device: str
    confidence_threshold: float
    schema_version: str = IMAGE_MODEL_RUNTIME_CONFIG_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "artifact_root",
            "model_manifest_ref",
            "schema_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self,
            "model_manifest_digest",
            _digest(self.model_manifest_digest, "model_manifest_digest"),
        )
        device = _required_text(self.device, "device").lower()
        if device not in SUPPORTED_RUNTIME_DEVICES:
            raise StreamingInferenceContractError(
                f"unsupported exact runtime device: {device}"
            )
        threshold = self.confidence_threshold
        if (
            isinstance(threshold, bool)
            or not isinstance(threshold, (int, float))
            or not math.isfinite(float(threshold))
            or not 0.0 <= float(threshold) <= 1.0
        ):
            raise StreamingInferenceContractError(
                "confidence_threshold must be finite and in 0..1"
            )
        object.__setattr__(self, "device", device)
        object.__setattr__(self, "confidence_threshold", float(threshold))

    def to_document(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "artifact_root": self.artifact_root,
            "model_manifest_ref": self.model_manifest_ref,
            "model_manifest_digest": self.model_manifest_digest,
            "device": self.device,
            "confidence_threshold": self.confidence_threshold,
        }

    @classmethod
    def from_document(cls, document: Mapping[str, object]) -> "ImageModelRuntimeConfig":
        required = {
            "schema_version",
            "artifact_root",
            "model_manifest_ref",
            "model_manifest_digest",
            "device",
            "confidence_threshold",
        }
        if not isinstance(document, Mapping) or set(document) != required:
            raise StreamingInferenceContractError(
                "image-model runtime configuration fields are unsupported"
            )
        if document.get("schema_version") != IMAGE_MODEL_RUNTIME_CONFIG_VERSION:
            raise StreamingInferenceContractError(
                "image-model runtime configuration schema is unsupported"
            )
        return cls(
            artifact_root=document["artifact_root"],
            model_manifest_ref=document["model_manifest_ref"],
            model_manifest_digest=document["model_manifest_digest"],
            device=document["device"],
            confidence_threshold=document["confidence_threshold"],
        )


def frame_ref_to_document(frame_ref: FrameReference) -> dict[str, object]:
    if not isinstance(frame_ref, FrameReference):
        raise TypeError("frame_ref must be a FrameReference")
    return {
        "session_id": frame_ref.session_id,
        "source_id": frame_ref.source_id,
        "frame_id": frame_ref.frame_id,
        "sequence": frame_ref.sequence,
        "coordinate_space_revision": frame_ref.coordinate_space_revision,
        "captured_at_ns": frame_ref.captured_at_ns,
        "media_timestamp_ns": frame_ref.media_timestamp_ns,
        "gap_count": frame_ref.gap_count,
        "metadata": portable_to_document(frame_ref.metadata),
    }


def frame_ref_from_document(document: Mapping[str, object]) -> FrameReference:
    required = {
        "session_id",
        "source_id",
        "frame_id",
        "sequence",
        "coordinate_space_revision",
        "captured_at_ns",
        "media_timestamp_ns",
        "gap_count",
        "metadata",
    }
    if not isinstance(document, Mapping) or set(document) != required:
        raise StreamingInferenceContractError("frame reference fields are unsupported")
    return FrameReference(
        session_id=document["session_id"],
        source_id=document["source_id"],
        frame_id=document["frame_id"],
        sequence=document["sequence"],
        coordinate_space_revision=document["coordinate_space_revision"],
        captured_at_ns=document["captured_at_ns"],
        media_timestamp_ns=document["media_timestamp_ns"],
        gap_count=document["gap_count"],
        metadata=document["metadata"],
    )


@dataclass(frozen=True, slots=True)
class ModelFramePrediction:
    """One model result bound to the exact source frame it consumed."""

    frame_ref: FrameReference
    model_id: str
    model_manifest_digest: str
    task_ref: str
    device: str
    latency_ms: float
    predictions: tuple[Mapping[str, Any], ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = MODEL_FRAME_PREDICTION_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.frame_ref, FrameReference):
            raise StreamingInferenceContractError(
                "frame_ref must be a FrameReference"
            )
        for field_name in ("model_id", "schema_version"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self,
            "model_manifest_digest",
            _digest(self.model_manifest_digest, "model_manifest_digest"),
        )
        task_ref = _required_text(self.task_ref, "task_ref")
        if task_ref not in SUPPORTED_MODEL_TASKS:
            raise StreamingInferenceContractError(
                f"unsupported model task: {task_ref}"
            )
        device = _required_text(self.device, "device").lower()
        if device not in SUPPORTED_RUNTIME_DEVICES:
            raise StreamingInferenceContractError(
                f"unsupported prediction device: {device}"
            )
        latency = self.latency_ms
        if (
            isinstance(latency, bool)
            or not isinstance(latency, (int, float))
            or not math.isfinite(float(latency))
            or float(latency) < 0.0
        ):
            raise StreamingInferenceContractError(
                "latency_ms must be finite and non-negative"
            )
        predictions = tuple(
            _json_mapping(prediction, "prediction") for prediction in self.predictions
        )
        object.__setattr__(self, "task_ref", task_ref)
        object.__setattr__(self, "device", device)
        object.__setattr__(self, "latency_ms", float(latency))
        object.__setattr__(self, "predictions", predictions)
        object.__setattr__(
            self,
            "metadata",
            _json_mapping(self.metadata, "metadata"),
        )

    def to_document(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "frame_ref": frame_ref_to_document(self.frame_ref),
            "model_id": self.model_id,
            "model_manifest_digest": self.model_manifest_digest,
            "task_ref": self.task_ref,
            "device": self.device,
            "latency_ms": self.latency_ms,
            "predictions": portable_to_document(self.predictions),
            "metadata": portable_to_document(self.metadata),
        }

    @classmethod
    def from_document(cls, document: Mapping[str, object]) -> "ModelFramePrediction":
        required = {
            "schema_version",
            "frame_ref",
            "model_id",
            "model_manifest_digest",
            "task_ref",
            "device",
            "latency_ms",
            "predictions",
            "metadata",
        }
        if not isinstance(document, Mapping) or set(document) != required:
            raise StreamingInferenceContractError(
                "model-frame prediction fields are unsupported"
            )
        if document.get("schema_version") != MODEL_FRAME_PREDICTION_VERSION:
            raise StreamingInferenceContractError(
                "model-frame prediction schema is unsupported"
            )
        raw_predictions = document["predictions"]
        if not isinstance(raw_predictions, list) or any(
            not isinstance(item, Mapping) for item in raw_predictions
        ):
            raise StreamingInferenceContractError("predictions must be a list of objects")
        if not isinstance(document["frame_ref"], Mapping) or not isinstance(
            document["metadata"], Mapping
        ):
            raise StreamingInferenceContractError(
                "prediction frame_ref and metadata must be objects"
            )
        return cls(
            frame_ref=frame_ref_from_document(document["frame_ref"]),
            model_id=document["model_id"],
            model_manifest_digest=document["model_manifest_digest"],
            task_ref=document["task_ref"],
            device=document["device"],
            latency_ms=document["latency_ms"],
            predictions=tuple(raw_predictions),
            metadata=document["metadata"],
        )


@runtime_checkable
class StreamingInferenceSession(Protocol):
    """Publish an inert owner before opening it on its preview worker.

    Stop requests never wait for I/O. Every terminal/restart path requires
    ``cleanup_complete is True``. ``terminal_receipt`` additionally proves a
    matching cooperative stop reply and actual target exit with code zero.
    Explicit cancellation may complete cleanup without that graceful receipt.
    """

    @property
    def model_id(self) -> str: ...

    @property
    def task_ref(self) -> str: ...

    @property
    def device(self) -> str: ...

    @property
    def cleanup_complete(self) -> bool: ...

    @property
    def terminal_receipt(self) -> bool: ...

    @property
    def cleanup_error_code(self) -> str: ...

    @property
    def error_code(self) -> str: ...

    @property
    def cancelled(self) -> bool: ...

    def open(self) -> None: ...

    def request_stop(self, reason: str) -> None: ...

    def infer(self, frame: SourceFrame) -> ModelFramePrediction: ...

    def close(self, reason: str) -> None: ...


__all__ = [
    "MODEL_FRAME_PREDICTION_VERSION",
    "IMAGE_MODEL_RUNTIME_CONFIG_VERSION",
    "STREAMING_INFERENCE_PROTOCOL_VERSION",
    "SUPPORTED_MODEL_TASKS",
    "SUPPORTED_RUNTIME_DEVICES",
    "ModelFramePrediction",
    "ImageModelRuntimeConfig",
    "StreamingInferenceContractError",
    "StreamingInferenceCancelledError",
    "StreamingInferenceError",
    "StreamingInferenceSession",
    "StreamingInferenceWorkerError",
    "frame_ref_from_document",
    "frame_ref_to_document",
]
