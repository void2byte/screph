from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import json
import math
from typing import Any


UAV_TELEMETRY_BUNDLE_SCHEMA = "uav-telemetry-bundle.v1"


@dataclass(frozen=True)
class UavTelemetrySample:
    timestamp_ms: float
    lat: float
    lon: float
    altitude_m: float
    roll_deg: float
    pitch_deg: float
    yaw_deg: float
    source: str = ""
    gimbal_pitch_deg: float | None = None
    gimbal_yaw_deg: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "UavTelemetrySample":
        if not isinstance(payload, Mapping):
            raise TypeError("UAV telemetry sample must be an object.")
        position = _mapping(payload.get("position"))
        attitude = _mapping(payload.get("attitude"))
        gimbal = _mapping(payload.get("gimbal"))
        return cls(
            timestamp_ms=_required_float(payload, "timestamp_ms"),
            lat=_required_float(payload, "lat", nested=position),
            lon=_required_float(payload, "lon", nested=position),
            altitude_m=_required_float(payload, "altitude_m", "alt_m", nested=position),
            roll_deg=_required_float(payload, "roll_deg", "roll", nested=attitude),
            pitch_deg=_required_float(payload, "pitch_deg", "pitch", nested=attitude),
            yaw_deg=_required_float(payload, "yaw_deg", "yaw", nested=attitude),
            source=str(payload.get("source") or ""),
            gimbal_pitch_deg=_optional_float(
                payload,
                "gimbal_pitch_deg",
                "gimbal_pitch",
                "pitch_deg",
                nested=gimbal,
            ),
            gimbal_yaw_deg=_optional_float(
                payload,
                "gimbal_yaw_deg",
                "gimbal_yaw",
                "yaw_deg",
                nested=gimbal,
            ),
            metadata=_json_metadata(_mapping(payload.get("metadata"))),
        )

    def __post_init__(self) -> None:
        values = {
            "timestamp_ms": self.timestamp_ms,
            "lat": self.lat,
            "lon": self.lon,
            "altitude_m": self.altitude_m,
            "roll_deg": self.roll_deg,
            "pitch_deg": self.pitch_deg,
            "yaw_deg": self.yaw_deg,
        }
        for key, value in values.items():
            _require_finite(key, value)
        if not -90.0 <= self.lat <= 90.0:
            raise ValueError("UAV telemetry latitude must be between -90 and 90.")
        if not -180.0 <= self.lon <= 180.0:
            raise ValueError("UAV telemetry longitude must be between -180 and 180.")
        if self.gimbal_pitch_deg is not None:
            _require_finite("gimbal_pitch_deg", self.gimbal_pitch_deg)
        if self.gimbal_yaw_deg is not None:
            _require_finite("gimbal_yaw_deg", self.gimbal_yaw_deg)
        object.__setattr__(self, "timestamp_ms", float(self.timestamp_ms))
        object.__setattr__(self, "lat", float(self.lat))
        object.__setattr__(self, "lon", float(self.lon))
        object.__setattr__(self, "altitude_m", float(self.altitude_m))
        object.__setattr__(self, "roll_deg", float(self.roll_deg))
        object.__setattr__(self, "pitch_deg", float(self.pitch_deg))
        object.__setattr__(self, "yaw_deg", float(self.yaw_deg))
        object.__setattr__(self, "source", str(self.source or ""))
        object.__setattr__(self, "metadata", _json_metadata(self.metadata))

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "timestamp_ms": self.timestamp_ms,
            "position": {
                "lat": self.lat,
                "lon": self.lon,
                "alt_m": self.altitude_m,
            },
            "attitude": {
                "roll_deg": self.roll_deg,
                "pitch_deg": self.pitch_deg,
                "yaw_deg": self.yaw_deg,
            },
        }
        if self.gimbal_pitch_deg is not None or self.gimbal_yaw_deg is not None:
            payload["gimbal"] = {
                "pitch_deg": self.gimbal_pitch_deg,
                "yaw_deg": self.gimbal_yaw_deg,
            }
        if self.source:
            payload["source"] = self.source
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload

    @property
    def roll(self) -> float:
        return self.roll_deg

    @property
    def pitch(self) -> float:
        return self.pitch_deg

    @property
    def yaw(self) -> float:
        return self.yaw_deg


@dataclass(frozen=True)
class UavTelemetryBundle:
    telemetry_id: str
    samples: tuple[UavTelemetrySample, ...]
    source_ref: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UAV_TELEMETRY_BUNDLE_SCHEMA

    def __post_init__(self) -> None:
        telemetry_id = str(self.telemetry_id or "").strip()
        if not telemetry_id:
            raise ValueError("UAV telemetry bundle telemetry_id is required.")
        samples = tuple(self.samples or ())
        if not samples:
            raise ValueError("UAV telemetry bundle must contain at least one sample.")
        if not all(isinstance(item, UavTelemetrySample) for item in samples):
            raise TypeError("UAV telemetry bundle samples must be UavTelemetrySample objects.")
        samples = tuple(sorted(samples, key=lambda item: item.timestamp_ms))
        object.__setattr__(self, "telemetry_id", telemetry_id)
        object.__setattr__(self, "samples", samples)
        object.__setattr__(self, "source_ref", str(self.source_ref or ""))
        object.__setattr__(self, "metadata", _json_metadata(self.metadata))
        if self.schema_version != UAV_TELEMETRY_BUNDLE_SCHEMA:
            raise ValueError("UAV telemetry bundle has an unsupported schema_version.")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "UavTelemetryBundle":
        if not isinstance(payload, Mapping):
            raise TypeError("UAV telemetry bundle payload must be an object.")
        return cls(
            telemetry_id=str(payload.get("telemetry_id") or ""),
            source_ref=str(payload.get("source_ref") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
            schema_version=str(payload.get("schema_version") or UAV_TELEMETRY_BUNDLE_SCHEMA),
            samples=tuple(
                UavTelemetrySample.from_dict(item)
                for item in payload.get("samples", []) or []
                if isinstance(item, Mapping)
            ),
        )

    @property
    def time_range_ms(self) -> tuple[float, float]:
        return (self.samples[0].timestamp_ms, self.samples[-1].timestamp_ms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "telemetry_id": self.telemetry_id,
            "source_ref": self.source_ref,
            "sample_count": len(self.samples),
            "time_range_ms": list(self.time_range_ms),
            "samples": [sample.to_dict() for sample in self.samples],
            "metadata": dict(self.metadata),
        }


def _required_float(
    payload: Mapping[str, Any],
    *keys: str,
    nested: Mapping[str, Any] | None = None,
) -> float:
    value = _lookup_value(payload, *keys, nested=nested)
    if value in (None, ""):
        raise ValueError("UAV telemetry sample is missing required field: " + "/".join(keys))
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "UAV telemetry sample field must be numeric: " + "/".join(keys)
        ) from exc
    _require_finite("/".join(keys), result)
    return result


def _optional_float(
    payload: Mapping[str, Any],
    *keys: str,
    nested: Mapping[str, Any] | None = None,
) -> float | None:
    value = _lookup_value(payload, *keys, nested=nested)
    if value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "UAV telemetry sample field must be numeric: " + "/".join(keys)
        ) from exc
    _require_finite("/".join(keys), result)
    return result


def _lookup_value(
    payload: Mapping[str, Any],
    *keys: str,
    nested: Mapping[str, Any] | None,
) -> Any:
    for key in keys:
        if key in payload:
            return payload[key]
    if nested is None:
        return None
    for key in keys:
        if key in nested:
            return nested[key]
    return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _require_finite(key: str, value: float) -> None:
    if not math.isfinite(float(value)):
        raise ValueError(f"UAV telemetry sample field must be finite: {key}")


def _json_metadata(value: Mapping[str, Any] | None) -> dict[str, Any]:
    metadata = dict(value or {})
    try:
        json.dumps(metadata, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("UAV telemetry metadata must be JSON-serializable.") from exc
    return metadata
