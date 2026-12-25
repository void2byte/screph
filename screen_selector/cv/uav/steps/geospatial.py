from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np

from ...methods.core.nodes import (
    TypedCVMethod,
)
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from .algorithm_helpers import (
    _calibration_contract,
    _frame_id,
    _map_pixel_to_wgs84,
    _telemetry_contract,
    _timestamp_ms,
)
from .step_helpers import (
    failure_result as _failure,
    geo_transform as _geo_transform,
    uav_payload as _uav_payload,
)


class UavGeoreferenceFrameStep(TypedCVMethod):
    name = "_UavGeoreferenceFrame"
    display_name = "Georeference Frame"
    step_type = "georeference_frame"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Frame"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Geo contract"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("require_telemetry", "Require telemetry", "bool", True),
            ParamDef("require_calibration", "Require calibration", "bool", True),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        uav = _uav_payload(state)
        telemetry = _telemetry_contract(uav)
        calibration = _calibration_contract(uav)
        if bool(params.get("require_telemetry", True)) and not telemetry:
            return _failure(
                self.step_type,
                "georeference_frame requires telemetry_ref or telemetry payload.",
                code="telemetry_missing",
            )
        if bool(params.get("require_calibration", True)) and not calibration:
            return _failure(
                self.step_type,
                "georeference_frame requires calibration_ref or calibration payload.",
                code="camera_calibration_missing",
            )
        transforms = dict(uav.get("transforms", {}) or {})
        transforms["frame_georeference"] = {
            "frame_id": _frame_id(state),
            "telemetry_present": bool(telemetry),
            "calibration_present": bool(calibration),
            "geo_transform_present": bool(_geo_transform(uav)),
        }
        uav["transforms"] = transforms
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.georeference_frame.telemetry_present": bool(telemetry),
                "uav.georeference_frame.calibration_present": bool(calibration),
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavProjectToGroundStep(TypedCVMethod):
    name = "_UavProjectToGround"
    display_name = "Project To Ground"
    step_type = "project_to_ground"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("detections", CVDataKind.DETECTIONS, "Detections"),)
    output_ports = (CVOutputPort("elements", CVDataKind.ELEMENTS, "Geo observations"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "output_space",
                "Output space",
                "choice",
                "geo_wgs84",
                choices=(Choice("geo_wgs84", "WGS84"),),
            ),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        uav = _uav_payload(state)
        transform = _geo_transform(uav)
        if not transform:
            return _failure(
                self.step_type,
                "project_to_ground requested geo output without a geo transform.",
                code="geo_transform_missing",
            )
        detections = list(state.get("detections") or uav.get("detections") or [])
        if not detections:
            return _failure(
                self.step_type,
                "project_to_ground requires detections from a previous UAV step.",
                code="uav_detections_missing",
            )
        observations: list[dict[str, Any]] = []
        for index, detection in enumerate(detections, start=1):
            centroid = dict(detection.get("centroid", {}) or {})
            try:
                lon, lat = _map_pixel_to_wgs84(
                    transform,
                    float(centroid.get("x")),
                    float(centroid.get("y")),
                )
            except Exception as exc:
                return _failure(
                    self.step_type,
                    f"project_to_ground could not apply geo transform: {exc}",
                    code="geo_transform_missing",
                    details={"transform": transform},
                )
            observations.append(
                {
                    "observation_id": f"geo_obs_{index:06d}",
                    "detection_id": str(detection.get("detection_id") or ""),
                    "frame_id": str(detection.get("frame_id") or _frame_id(state)),
                    "timestamp_ms": detection.get("timestamp_ms", _timestamp_ms(state)),
                    "space": "geo_wgs84",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [lon, lat],
                    },
                    "properties": {
                        "class_label": str(detection.get("class_label") or "object"),
                        "confidence": detection.get("confidence"),
                    },
                    "provenance": {
                        "transform": str(transform.get("transform_ref") or "inline"),
                    },
                }
            )
        uav["geo_observations"] = observations
        return CVResult(
            elements=observations,
            data={"uav": uav, "elements": observations},
            metrics={"uav.project_to_ground.count": len(observations)},
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


__all__ = [
    "UavGeoreferenceFrameStep",
    "UavProjectToGroundStep",
]
