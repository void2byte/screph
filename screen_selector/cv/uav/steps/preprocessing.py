from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
import numpy as np

from ...methods.core.nodes import (
    ImageToImageStep,
)
from ...methods.core.schema import Choice, ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.spatial import CVSpatialUpdate
from ...methods.core.types import (
    CVResult,
    CVResultStatus,
)
from .algorithm_helpers import (
    _clahe_luma,
    _equalize_luma,
    _has_frame_time,
    _valid_image,
)
from .step_helpers import (
    failure_result as _failure,
    uav_payload as _uav_payload,
)


class UavRoiExtractStep(ImageToImageStep):
    name = "_UavRoiExtract"
    display_name = "UAV ROI Extract"
    step_type = "uav_roi_extract"
    category = "uav"
    changes_geometry = True

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("x", "X", "int", 0, 0, 100000, 1),
            ParamDef("y", "Y", "int", 0, 0, 100000, 1),
            ParamDef("width", "Width", "int", 0, 0, 100000, 1),
            ParamDef("height", "Height", "int", 0, 0, 100000, 1),
            ParamDef("allow_clamp", "Allow clamp", "bool", False),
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
                self.step_type, "uav_roi_extract requires a non-empty image."
            )
        try:
            x = int(params.get("x", 0) or 0)
            y = int(params.get("y", 0) or 0)
            width = int(params.get("width", 0) or 0)
            height = int(params.get("height", 0) or 0)
        except (TypeError, ValueError) as exc:
            return _failure(
                self.step_type, f"uav_roi_extract ROI params are invalid: {exc}"
            )
        if width <= 0 or height <= 0:
            return _failure(
                self.step_type, "uav_roi_extract width and height must be positive."
            )

        image_height, image_width = img.shape[:2]
        requested = {"x": x, "y": y, "width": width, "height": height}
        if bool(params.get("allow_clamp", False)):
            x1 = max(0, min(x, image_width))
            y1 = max(0, min(y, image_height))
            x2 = max(x1, min(x + width, image_width))
            y2 = max(y1, min(y + height, image_height))
        else:
            x1, y1, x2, y2 = x, y, x + width, y + height
            if x1 < 0 or y1 < 0 or x2 > image_width or y2 > image_height:
                return _failure(
                    self.step_type,
                    "uav_roi_extract ROI is outside image bounds.",
                    details={
                        "image_width": image_width,
                        "image_height": image_height,
                        "requested_roi": requested,
                    },
                )
        if x2 <= x1 or y2 <= y1:
            return _failure(
                self.step_type,
                "uav_roi_extract ROI is empty after bounds handling.",
                details={
                    "image_width": image_width,
                    "image_height": image_height,
                    "requested_roi": requested,
                },
            )

        out = img[y1:y2, x1:x2].copy()
        roi = {
            "space": "frame_px",
            "x": x1,
            "y": y1,
            "width": int(x2 - x1),
            "height": int(y2 - y1),
            "requested": requested,
            "clamped": (x1, y1, x2 - x1, y2 - y1) != (x, y, width, height),
            "source_shape": [int(image_height), int(image_width)],
        }
        uav = _uav_payload(state)
        preprocessing = dict(uav.get("preprocessing", {}) or {})
        preprocessing["roi"] = roi
        uav["preprocessing"] = preprocessing
        return CVResult(
            image=out,
            data={"uav": uav},
            metrics={
                "uav.roi_extract.x": x1,
                "uav.roi_extract.y": y1,
                "uav.roi_extract.width": int(x2 - x1),
                "uav.roi_extract.height": int(y2 - y1),
                "uav.roi_extract.clamped": roi["clamped"],
            },
            spatial_update=CVSpatialUpdate.from_matrix(
                ((1.0, 0.0, -float(x1)), (0.0, 1.0, -float(y1)), (0.0, 0.0, 1.0)),
                output_shape=out.shape,
                changes_geometry=True,
                reason=self.step_type,
            ),
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavNormalizeImageStep(ImageToImageStep):
    name = "_UavNormalizeImage"
    display_name = "UAV Normalize Image"
    step_type = "uav_normalize_image"
    category = "uav"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "method",
                "Method",
                "choice",
                "none",
                choices=(
                    Choice("none", "None"),
                    Choice("grayscale", "Grayscale"),
                    Choice("equalize_luma", "Equalize luma"),
                    Choice("clahe_luma", "CLAHE luma"),
                ),
            ),
            ParamDef("clip_limit", "CLAHE clip limit", "float", 2.0, 0.1, 40.0, 0.1),
            ParamDef("tile_grid_size", "CLAHE tile grid", "int", 8, 1, 64, 1),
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
                self.step_type, "uav_normalize_image requires a non-empty image."
            )
        method = str(params.get("method", "none") or "none").strip().lower()
        try:
            clip_limit = float(params.get("clip_limit", 2.0) or 2.0)
            tile_grid_size = int(params.get("tile_grid_size", 8) or 8)
        except (TypeError, ValueError) as exc:
            return _failure(
                self.step_type, f"uav_normalize_image params are invalid: {exc}"
            )
        if clip_limit <= 0.0:
            return _failure(
                self.step_type, "uav_normalize_image clip_limit must be positive."
            )
        if tile_grid_size <= 0:
            return _failure(
                self.step_type, "uav_normalize_image tile_grid_size must be positive."
            )

        if method == "none":
            out = img.copy()
        elif method == "grayscale":
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
            out = gray.copy()
        elif method == "equalize_luma":
            out = _equalize_luma(img)
        elif method == "clahe_luma":
            out = _clahe_luma(img, clip_limit=clip_limit, tile_grid_size=tile_grid_size)
        else:
            return _failure(
                self.step_type,
                "uav_normalize_image method must be one of: none, grayscale, equalize_luma, clahe_luma.",
                details={"method": method},
            )

        uav = _uav_payload(state)
        preprocessing = dict(uav.get("preprocessing", {}) or {})
        preprocessing["normalization"] = {
            "method": method,
            "clip_limit": clip_limit if method == "clahe_luma" else None,
            "tile_grid_size": tile_grid_size if method == "clahe_luma" else None,
            "input_shape": [int(item) for item in img.shape],
            "output_shape": [int(item) for item in out.shape],
        }
        uav["preprocessing"] = preprocessing
        return CVResult(
            image=out,
            data={"uav": uav},
            metrics={
                "uav.normalize_image.method": method,
                "uav.normalize_image.input_mean": float(np.mean(img)),
                "uav.normalize_image.output_mean": float(np.mean(out)),
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavSampleVideoFramesStep(ImageToImageStep):
    name = "_UavSampleVideoFrames"
    display_name = "Sample Video Frames"
    step_type = "sample_video_frames"
    category = "uav"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("fps", "FPS", "float", 2.0, 0.01, 240.0, 0.1, decimals=2),
            ParamDef("require_frame_time", "Require frame time", "bool", True),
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
        try:
            fps = float(params.get("fps", 2.0) or 0.0)
        except (TypeError, ValueError) as exc:
            return _failure(
                self.step_type, f"sample_video_frames fps is invalid: {exc}"
            )
        if fps <= 0.0:
            return _failure(self.step_type, "sample_video_frames fps must be positive.")
        uav = _uav_payload(state)
        frame = dict(uav.get("frame", {}) or {})
        if bool(params.get("require_frame_time", True)) and not _has_frame_time(frame):
            return _failure(
                self.step_type,
                "sample_video_frames requires frame timestamp_ms or mission_time.",
                code="frame_time_missing",
            )
        uav["frame_sampling"] = {
            "fps": fps,
            "source_frame_id": str(frame.get("frame_id") or ""),
            "timestamp_ms": frame.get("timestamp_ms"),
        }
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.sample_video_frames.fps": fps,
                "uav.sample_video_frames.has_frame_time": _has_frame_time(frame),
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavStabilizeFramesStep(ImageToImageStep):
    name = "_UavStabilizeFrames"
    display_name = "Stabilize Frames"
    step_type = "stabilize_frames"
    category = "uav"

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "method",
                "Method",
                "choice",
                "identity",
                choices=(
                    Choice("identity", "Identity"),
                    Choice("feature_based", "Feature based"),
                ),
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
        method = str(params.get("method", "identity") or "identity").strip().lower()
        if method != "identity":
            return _failure(
                self.step_type,
                "stabilize_frames currently supports only method='identity' "
                "without a multi-frame motion contract.",
                code="unsupported_source_adapter",
                details={"method": method},
            )
        uav = _uav_payload(state)
        uav["stabilization"] = {"method": method, "changed_geometry": False}
        return CVResult(
            data={"uav": uav},
            metrics={"uav.stabilize_frames.method": method},
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


__all__ = [
    "UavRoiExtractStep",
    "UavNormalizeImageStep",
    "UavSampleVideoFramesStep",
    "UavStabilizeFramesStep",
]
