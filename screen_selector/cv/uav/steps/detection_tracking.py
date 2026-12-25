from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np

from ...methods.core.nodes import (
    ImageToContoursMethod,
    ImageToDetectionsMethod,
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
    _classes,
    _frame_id,
    _has_frame_time,
    _threshold_blob_detections,
    _timestamp_ms,
    _valid_image,
)
from .step_helpers import (
    contour_polygon as _contour_polygon,
    failure_result as _failure,
    uav_payload as _uav_payload,
)


def _threshold_param(params: Dict[str, Any]) -> int:
    value = params.get("threshold")
    # Zero is a valid threshold; only a missing value selects the default.
    return 127 if value in (None, "") else int(value)


class UavSegmentRegionsStep(ImageToContoursMethod):
    name = "_UavSegmentRegions"
    display_name = "Segment Regions"
    step_type = "segment_regions"
    category = "uav"
    pipeline_only = True
    supports_ui = False

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "method",
                "Method",
                "choice",
                "threshold",
                choices=(
                    Choice("threshold", "Threshold"),
                    Choice("adaptive_threshold", "Adaptive threshold"),
                ),
            ),
            ParamDef("threshold", "Threshold", "int", 127, 0, 255, 1),
            ParamDef("adaptive_block_size", "Adaptive block", "int", 11, 3, 255, 2),
            ParamDef("adaptive_c", "Adaptive C", "float", 2.0, -50.0, 50.0, 0.5),
            ParamDef("min_area", "Min area", "float", 25.0, 0.0, 1000000000.0, 1.0),
            ParamDef("max_regions", "Max regions", "int", 1000, 1, 1000000, 1),
            ParamDef(
                "approx_epsilon_px", "Approx epsilon", "float", 1.0, 0.0, 1000.0, 0.1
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
        if not _valid_image(img):
            return _failure(
                self.step_type, "segment_regions requires a non-empty image."
            )
        method = str(params.get("method", "threshold") or "threshold").strip().lower()
        try:
            threshold = _threshold_param(params)
            adaptive_block_size = int(params.get("adaptive_block_size", 11) or 11)
            adaptive_c = float(params.get("adaptive_c", 2.0) or 0.0)
            min_area = float(params.get("min_area", 25.0) or 0.0)
            max_regions = int(params.get("max_regions", 1000) or 1000)
            approx_epsilon_px = float(params.get("approx_epsilon_px", 1.0) or 0.0)
        except (TypeError, ValueError) as exc:
            return _failure(
                self.step_type, f"segment_regions params are invalid: {exc}"
            )
        if threshold < 0 or threshold > 255:
            return _failure(
                self.step_type,
                "segment_regions threshold must be in [0, 255].",
                code="invalid_uav_action_contract",
            )
        if min_area < 0.0:
            return _failure(
                self.step_type,
                "segment_regions min_area must be non-negative.",
                code="invalid_uav_action_contract",
            )
        if max_regions <= 0:
            return _failure(
                self.step_type,
                "segment_regions max_regions must be positive.",
                code="invalid_uav_action_contract",
            )
        if approx_epsilon_px < 0.0:
            return _failure(
                self.step_type,
                "segment_regions approx_epsilon_px must be non-negative.",
                code="invalid_uav_action_contract",
            )
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        if method == "threshold":
            _used, mask = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
        elif method == "adaptive_threshold":
            if adaptive_block_size < 3 or adaptive_block_size % 2 == 0:
                return _failure(
                    self.step_type,
                    "segment_regions adaptive_block_size must be an odd integer >= 3.",
                    code="invalid_uav_action_contract",
                )
            mask = cv2.adaptiveThreshold(
                gray,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY,
                adaptive_block_size,
                adaptive_c,
            )
        else:
            return _failure(
                self.step_type,
                "segment_regions method must be 'threshold' or 'adaptive_threshold'.",
                details={"method": method},
            )

        contours, _hierarchy = cv2.findContours(
            mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        contours = sorted(contours, key=cv2.contourArea, reverse=True)
        segments: list[dict[str, Any]] = []
        kept_contours: list[np.ndarray] = []
        frame_id = _frame_id(state)
        timestamp_ms = _timestamp_ms(state)
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < min_area:
                continue
            if len(segments) >= max_regions:
                break
            kept_contours.append(contour)
            x, y, width, height = cv2.boundingRect(contour)
            moments = cv2.moments(contour)
            if float(moments.get("m00") or 0.0) != 0.0:
                centroid_x = float(moments["m10"] / moments["m00"])
                centroid_y = float(moments["m01"] / moments["m00"])
            else:
                centroid_x = float(x + width / 2.0)
                centroid_y = float(y + height / 2.0)
            if approx_epsilon_px > 0.0:
                polygon = cv2.approxPolyDP(contour, approx_epsilon_px, True)
            else:
                polygon = contour
            segments.append(
                {
                    "segment_id": f"seg_{len(segments) + 1:06d}",
                    "frame_id": frame_id,
                    "timestamp_ms": timestamp_ms,
                    "space": "frame_px",
                    "area_px2": area,
                    "bbox": {
                        "x": float(x),
                        "y": float(y),
                        "width": float(width),
                        "height": float(height),
                    },
                    "centroid": {"x": centroid_x, "y": centroid_y},
                    "polygon": _contour_polygon(polygon),
                    "backend": method,
                }
            )
        uav = _uav_payload(state)
        uav["segments"] = segments
        return CVResult(
            mask=mask,
            contours=kept_contours,
            data={"uav": uav, "segments": segments},
            metrics={
                "uav.segment_regions.count": len(segments),
                "uav.segment_regions.backend": method,
            },
            status=CVResultStatus.OK if segments else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


class UavDetectObjectsStep(ImageToDetectionsMethod):
    name = "_UavDetectObjects"
    display_name = "Detect Objects"
    step_type = "detect_objects"
    category = "uav"
    pipeline_only = True
    supports_ui = False

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "backend",
                "Backend",
                "choice",
                "threshold_blobs",
                choices=(
                    Choice("threshold_blobs", "Threshold blobs"),
                    Choice("model_runtime", "Model runtime"),
                ),
            ),
            ParamDef("classes", "Classes", "str", "object"),
            ParamDef("threshold", "Threshold", "int", 127, 0, 255, 1),
            ParamDef("min_area", "Min area", "float", 25.0, 0.0, 1000000000.0, 1.0),
            ParamDef("min_confidence", "Min confidence", "float", 0.5, 0.0, 1.0, 0.01),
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
        if not _valid_image(img):
            return _failure(
                self.step_type, "detect_objects requires a non-empty image."
            )
        backend = str(params.get("backend", "threshold_blobs") or "").strip().lower()
        if backend != "threshold_blobs":
            return _failure(
                self.step_type,
                "detect_objects backend requires model runtime that is not configured.",
                code="uav_model_runtime_missing",
                details={"backend": backend},
            )
        classes = _classes(params.get("classes"))
        threshold = _threshold_param(params)
        min_area = float(params.get("min_area", 25.0) or 0.0)
        scope = str(params.get("scope", "single_frame") or "").strip().lower()
        if scope != "single_frame":
            return _failure(
                self.step_type,
                "detect_objects is a single-frame UAV step; temporal "
                "execution belongs to Video CV.",
                code="uav_temporal_scope_removed",
            )
        detections, mask = _threshold_blob_detections(
            img,
            threshold=threshold,
            min_area=min_area,
            class_label=classes[0],
            backend=backend,
            frame_id=_frame_id(state),
            timestamp_ms=_timestamp_ms(state),
            frame_order=0,
            detection_id_prefix="det",
        )
        uav = _uav_payload(state)
        uav["detections"] = detections
        return CVResult(
            detections=detections,
            mask=mask,
            data={"uav": uav, "detections": detections},
            metrics={
                "uav.detect_objects.count": len(detections),
                "uav.detect_objects.backend": backend,
                "uav.detect_objects.scope": scope,
            },
            status=CVResultStatus.OK if detections else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


class UavTrackObjectsStep(TypedCVMethod):
    name = "_UavTrackObjects"
    display_name = "Track Objects"
    step_type = "track_objects"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("detections", CVDataKind.DETECTIONS, "Detections"),)
    output_ports = (CVOutputPort("elements", CVDataKind.ELEMENTS, "Tracks"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return ()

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
        tracker = str(params.get("tracker", "single_frame") or "").strip().lower()
        if tracker != "single_frame":
            return _failure(
                self.step_type,
                "track_objects is a single-frame UAV step; temporal "
                "tracking belongs to Video CV.",
                code="uav_temporal_tracker_removed",
                details={"tracker": tracker},
            )
        uav = _uav_payload(state)
        detections = list(state.get("detections") or uav.get("detections") or [])
        if not detections:
            return _failure(
                self.step_type,
                "track_objects requires detections from a previous UAV step.",
                code="uav_detections_missing",
            )
        frame = dict(uav.get("frame", {}) or {})
        if not _has_frame_time(frame):
            return _failure(
                self.step_type,
                "track_objects requires frame timestamp_ms or mission_time.",
                code="frame_time_missing",
            )
        tracks = []
        for index, detection in enumerate(detections, start=1):
            detection_id = str(detection.get("detection_id") or f"det_{index:06d}")
            tracks.append(
                {
                    "track_id": f"track_{index:06d}",
                    "frame_id": str(
                        detection.get("frame_id") or frame.get("frame_id") or ""
                    ),
                    "timestamp_ms": detection.get(
                        "timestamp_ms", frame.get("timestamp_ms")
                    ),
                    "detection_refs": [detection_id],
                    "observations": [dict(detection)],
                    "class_label": str(detection.get("class_label") or "object"),
                    "provenance": {
                        "tracker": tracker,
                        "source_detection_id": detection_id,
                        "frame_count": 1,
                    },
                }
            )
        uav["tracks"] = tracks
        return CVResult(
            elements=tracks,
            data={"uav": uav, "elements": tracks},
            metrics={"uav.track_objects.count": len(tracks)},
            status=CVResultStatus.OK if tracks else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


__all__ = [
    "UavSegmentRegionsStep",
    "UavDetectObjectsStep",
    "UavTrackObjectsStep",
]
