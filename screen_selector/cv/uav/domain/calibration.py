from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
import json
import math
from typing import Any


UAV_CAMERA_CALIBRATION_SCHEMA = "uav-camera-calibration.v1"


@dataclass(frozen=True)
class UavCameraCalibrationBundle:
    calibration_id: str
    camera_model: str
    image_size: dict[str, int]
    intrinsics: dict[str, float]
    distortion: dict[str, Any] = field(default_factory=dict)
    valid_for_source_kinds: tuple[str, ...] = ()
    source_ref: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UAV_CAMERA_CALIBRATION_SCHEMA

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "UavCameraCalibrationBundle":
        if not isinstance(payload, Mapping):
            raise TypeError("UAV camera calibration payload must be an object.")
        schema_version = str(payload.get("schema_version") or UAV_CAMERA_CALIBRATION_SCHEMA)
        if schema_version != UAV_CAMERA_CALIBRATION_SCHEMA:
            raise ValueError("UAV camera calibration has an unsupported schema_version.")
        return cls(
            calibration_id=str(payload.get("calibration_id") or ""),
            camera_model=str(payload.get("camera_model") or ""),
            image_size=_image_size(payload.get("image_size")),
            intrinsics=_intrinsics(payload.get("intrinsics")),
            distortion=_distortion(payload.get("distortion")),
            valid_for_source_kinds=tuple(
                str(item or "").strip()
                for item in payload.get("valid_for_source_kinds", []) or []
                if str(item or "").strip()
            ),
            source_ref=str(payload.get("source_ref") or ""),
            metadata=_json_metadata(
                payload.get("metadata") if isinstance(payload.get("metadata"), Mapping) else None
            ),
            schema_version=schema_version,
        )

    def __post_init__(self) -> None:
        calibration_id = str(self.calibration_id or "").strip()
        if not calibration_id:
            raise ValueError("UAV camera calibration calibration_id is required.")
        camera_model = str(self.camera_model or "").strip()
        if not camera_model:
            raise ValueError("UAV camera calibration camera_model is required.")
        image_size = _image_size(self.image_size)
        intrinsics = _intrinsics(self.intrinsics)
        distortion = _distortion(self.distortion)
        object.__setattr__(self, "calibration_id", calibration_id)
        object.__setattr__(self, "camera_model", camera_model)
        object.__setattr__(self, "image_size", image_size)
        object.__setattr__(self, "intrinsics", intrinsics)
        object.__setattr__(self, "distortion", distortion)
        object.__setattr__(
            self,
            "valid_for_source_kinds",
            tuple(str(item) for item in self.valid_for_source_kinds if str(item)),
        )
        object.__setattr__(self, "source_ref", str(self.source_ref or ""))
        object.__setattr__(self, "metadata", _json_metadata(self.metadata))
        if self.schema_version != UAV_CAMERA_CALIBRATION_SCHEMA:
            raise ValueError("UAV camera calibration has an unsupported schema_version.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "calibration_id": self.calibration_id,
            "camera_model": self.camera_model,
            "image_size": dict(self.image_size),
            "intrinsics": dict(self.intrinsics),
            "distortion": dict(self.distortion),
            "valid_for_source_kinds": list(self.valid_for_source_kinds),
            "source_ref": self.source_ref,
            "metadata": dict(self.metadata),
        }


def _image_size(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping):
        raise ValueError("UAV camera calibration missing required image_size.")
    payload = _mapping(value)
    width = _required_int(payload, "width", context="image_size")
    height = _required_int(payload, "height", context="image_size")
    if width <= 0 or height <= 0:
        raise ValueError("UAV camera calibration image_size width/height must be positive.")
    return _AttrDict({"width": width, "height": height})


def _intrinsics(value: Any) -> dict[str, float]:
    if not isinstance(value, Mapping):
        raise ValueError("UAV camera calibration missing required intrinsics.")
    payload = _mapping(value)
    result = {
        key: _required_float(payload, key, context="intrinsics")
        for key in ("fx", "fy", "cx", "cy")
    }
    if result["fx"] <= 0 or result["fy"] <= 0:
        raise ValueError("UAV camera calibration intrinsics fx/fy must be positive.")
    return _AttrDict(result)


def _distortion(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return _AttrDict({"model": "", "coeffs": []})
    payload = _mapping(value)
    coeffs = payload.get("coeffs", [])
    if not isinstance(coeffs, Sequence) or isinstance(coeffs, (str, bytes)):
        raise ValueError("UAV camera calibration distortion coeffs must be a list.")
    return _AttrDict({
        "model": str(payload.get("model") or ""),
        "coeffs": [_finite_float(item, "distortion.coeffs") for item in coeffs],
    })


def _required_int(payload: Mapping[str, Any], key: str, *, context: str) -> int:
    if key not in payload or payload[key] in (None, ""):
        raise ValueError(f"UAV camera calibration missing required {context}.{key}.")
    try:
        return int(payload[key])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"UAV camera calibration {context}.{key} must be an integer.") from exc


def _required_float(payload: Mapping[str, Any], key: str, *, context: str) -> float:
    if key not in payload or payload[key] in (None, ""):
        raise ValueError(f"UAV camera calibration missing required {context}.{key}.")
    return _finite_float(payload[key], f"{context}.{key}")


def _finite_float(value: Any, key: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"UAV camera calibration {key} must be numeric.") from exc
    if not math.isfinite(result):
        raise ValueError(f"UAV camera calibration {key} must be finite.")
    return result


def _mapping(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("UAV camera calibration field must be an object.")
    return value


def _json_metadata(value: Mapping[str, Any] | None) -> dict[str, Any]:
    metadata = dict(value or {})
    try:
        json.dumps(metadata, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("UAV camera calibration metadata must be JSON-serializable.") from exc
    return metadata


class _AttrDict(dict):
    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
