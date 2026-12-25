from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping

import numpy as np


UAV_SOURCE_BUNDLE_SCHEMA = "uav-source-bundle.v1"


@dataclass(frozen=True)
class UavSourceBundle:
    source_id: str
    source_kind: str = "image_file"
    media_refs: tuple[str, ...] = ()
    frame_index_ref: str = ""
    telemetry_ref: str = ""
    calibration_ref: str = ""
    geo_transform_ref: str = ""
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UAV_SOURCE_BUNDLE_SCHEMA

    @classmethod
    def from_dict(cls, payload: Any) -> "UavSourceBundle":
        if payload in (None, ""):
            return cls(source_id="")
        if not isinstance(payload, Mapping):
            raise ValueError("UAV source bundle payload must be an object.")
        schema_version = str(payload.get("schema_version") or UAV_SOURCE_BUNDLE_SCHEMA)
        if schema_version != UAV_SOURCE_BUNDLE_SCHEMA:
            raise ValueError("UAV source bundle has an unsupported schema_version.")
        return cls(
            source_id=str(payload.get("source_id") or ""),
            source_kind=str(payload.get("source_kind") or "image_file"),
            media_refs=tuple(str(item) for item in payload.get("media_refs", []) or []),
            frame_index_ref=str(payload.get("frame_index_ref") or ""),
            telemetry_ref=str(payload.get("telemetry_ref") or ""),
            calibration_ref=str(payload.get("calibration_ref") or ""),
            geo_transform_ref=str(payload.get("geo_transform_ref") or ""),
            notes=str(payload.get("notes") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
            schema_version=schema_version,
        )

    def has_frame_time_contract(self) -> bool:
        metadata = dict(self.metadata or {})
        return bool(
            self.frame_index_ref
            or metadata.get("frame_time_required")
            or metadata.get("frame_time_available")
        )

    def has_telemetry_contract(self) -> bool:
        metadata = dict(self.metadata or {})
        return bool(self.telemetry_ref or metadata.get("telemetry"))

    def has_calibration_contract(self) -> bool:
        metadata = dict(self.metadata or {})
        return bool(self.calibration_ref or metadata.get("calibration"))

    def has_geo_transform_contract(self) -> bool:
        metadata = dict(self.metadata or {})
        return bool(
            self.geo_transform_ref
            or metadata.get("geo_transform")
            or metadata.get("pixel_to_wgs84")
            or metadata.get("pixel_to_geo")
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_id": self.source_id,
            "source_kind": self.source_kind,
            "media_refs": list(self.media_refs),
            "frame_index_ref": self.frame_index_ref,
            "telemetry_ref": self.telemetry_ref,
            "calibration_ref": self.calibration_ref,
            "geo_transform_ref": self.geo_transform_ref,
            "notes": self.notes,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class UavFrameInput:
    source_ref: str
    image: np.ndarray = field(repr=False, compare=False)
    frame_id: str = ""
    frame_index: int | None = None
    timestamp_ms: float | None = None
    media_ref: str = ""
    telemetry: dict[str, Any] = field(default_factory=dict)
    calibration: dict[str, Any] = field(default_factory=dict)
    geo_transform: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    content_hash: str = field(init=False)

    def __post_init__(self) -> None:
        source_ref = str(self.source_ref or "").strip()
        if not source_ref:
            raise ValueError("UAV frame input source_ref is required.")
        if not isinstance(self.image, np.ndarray):
            raise TypeError("UAV frame input image must be a numpy array.")
        if self.image.size <= 0 or self.image.ndim not in {2, 3}:
            raise ValueError("UAV frame input image must be a non-empty 2D or 3D array.")
        snapshot = np.ascontiguousarray(self.image).copy()
        snapshot.setflags(write=False)
        object.__setattr__(self, "source_ref", source_ref)
        object.__setattr__(self, "image", snapshot)
        object.__setattr__(self, "frame_id", str(self.frame_id or source_ref))
        object.__setattr__(self, "media_ref", str(self.media_ref or ""))
        object.__setattr__(self, "telemetry", _json_metadata(self.telemetry))
        object.__setattr__(self, "calibration", _json_metadata(self.calibration))
        object.__setattr__(self, "geo_transform", _json_metadata(self.geo_transform))
        object.__setattr__(self, "metadata", _json_metadata(self.metadata))
        object.__setattr__(self, "content_hash", _image_content_hash(snapshot))

    def provenance(self) -> dict[str, Any]:
        height, width = self.image.shape[:2]
        return {
            "source_ref": self.source_ref,
            "frame_id": self.frame_id or self.source_ref,
            "frame_index": self.frame_index,
            "timestamp_ms": self.timestamp_ms,
            "media_ref": self.media_ref,
            "shape": [int(height), int(width)],
            "dtype": str(self.image.dtype),
            "content_hash": self.content_hash,
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class UavInputBundle:
    frames: dict[str, UavFrameInput]

    def __post_init__(self) -> None:
        if not isinstance(self.frames, Mapping):
            raise TypeError("UAV input frames must be a source_ref mapping.")
        frames: dict[str, UavFrameInput] = {}
        for source_ref, frame in self.frames.items():
            key = str(source_ref or "").strip()
            if not key:
                raise ValueError("UAV input bundle source_ref values must not be empty.")
            if not isinstance(frame, UavFrameInput):
                raise TypeError("UAV input bundle values must be UavFrameInput objects.")
            if frame.source_ref != key:
                raise ValueError("UAV input bundle key must match frame source_ref.")
            if key in frames:
                raise ValueError("UAV input bundle source_ref values must be unique.")
            frames[key] = frame
        if not frames:
            raise ValueError("UAV input bundle must contain at least one frame.")
        object.__setattr__(self, "frames", frames)

    @classmethod
    def from_frames(
        cls,
        frames: Mapping[str, np.ndarray],
        *,
        timestamps_ms: Mapping[str, float] | None = None,
        geo_transforms: Mapping[str, dict[str, Any]] | None = None,
    ) -> "UavInputBundle":
        timestamps = dict(timestamps_ms or {})
        transforms = dict(geo_transforms or {})
        return cls(
            {
                str(source_ref): UavFrameInput(
                    source_ref=str(source_ref),
                    image=image,
                    frame_id=str(source_ref),
                    timestamp_ms=(
                        float(timestamps[str(source_ref)])
                        if str(source_ref) in timestamps
                        else None
                    ),
                    geo_transform=dict(transforms.get(str(source_ref), {}) or {}),
                )
                for source_ref, image in frames.items()
            }
        )

    def get(self, source_ref: str) -> UavFrameInput | None:
        return self.frames.get(str(source_ref or ""))

    def source_refs(self) -> tuple[str, ...]:
        return tuple(self.frames)


def _image_content_hash(image: np.ndarray) -> str:
    digest = hashlib.sha256()
    digest.update(str(image.dtype).encode("ascii"))
    digest.update(b"\0")
    digest.update(",".join(str(value) for value in image.shape).encode("ascii"))
    digest.update(b"\0")
    digest.update(memoryview(image).cast("B"))
    return f"sha256:{digest.hexdigest()}"


def _json_metadata(value: Mapping[str, Any] | None) -> dict[str, Any]:
    metadata = dict(value or {})
    try:
        json.dumps(metadata, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("UAV input metadata must be JSON-serializable.") from exc
    return metadata
