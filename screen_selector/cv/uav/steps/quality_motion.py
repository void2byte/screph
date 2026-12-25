from __future__ import annotations

from typing import Any, Dict, Tuple

import cv2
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
    _change_bbox_for_current_roi,
    _frame_id,
    _timestamp_ms,
    _uav_roi,
    _valid_image,
    _validate_temporal_timestamps,
)
from .step_helpers import (
    failure_result as _failure,
    keyframe_score as _keyframe_score,
    optional_number as _optional_number,
    quality_rows as _quality_rows,
    uav_payload as _uav_payload,
)


class UavQualityCheckStep(TypedCVMethod):
    name = "_UavQualityCheck"
    display_name = "Quality Check"
    step_type = "quality_check"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Frame"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Quality"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("blur_min", "Blur min", "float", 10.0, 0.0, 1000000.0, 1.0),
            ParamDef("mean_min", "Mean min", "float", 1.0, 0.0, 255.0, 1.0),
            ParamDef("mean_max", "Mean max", "float", 254.0, 0.0, 255.0, 1.0),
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
            return _failure(self.step_type, "quality_check requires a non-empty image.")
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        mean_value = float(np.mean(gray))
        blur_min = float(params.get("blur_min", 10.0) or 0.0)
        mean_min = float(params.get("mean_min", 1.0) or 0.0)
        mean_max = float(params.get("mean_max", 254.0) or 255.0)
        passed = blur_score >= blur_min and mean_min <= mean_value <= mean_max
        row = {
            "code": self.step_type,
            "frame_id": _frame_id(state),
            "timestamp_ms": _timestamp_ms(state),
            "blur_score": blur_score,
            "mean_luma": mean_value,
            "passed": passed,
        }
        uav = _uav_payload(state)
        quality = list(uav.get("quality", []) or [])
        quality.append(row)
        uav["quality"] = quality
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.quality.blur_score": blur_score,
                "uav.quality.mean_luma": mean_value,
                "uav.quality.passed": passed,
            },
            status=CVResultStatus.OK if passed else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


class UavDetectOutlierFramesStep(TypedCVMethod):
    name = "_UavDetectOutlierFrames"
    display_name = "Detect Outlier Frames"
    step_type = "detect_outlier_frames"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "Frame quality"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Quality outliers"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("blur_min", "Blur min", "float", 10.0, 0.0, 1000000.0, 1.0),
            ParamDef("mean_min", "Mean min", "float", 1.0, 0.0, 255.0, 1.0),
            ParamDef("mean_max", "Mean max", "float", 254.0, 0.0, 255.0, 1.0),
            ParamDef("include_failed_quality", "Include failed quality", "bool", True),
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
        quality_rows = _quality_rows(uav)
        if not quality_rows:
            return _failure(
                self.step_type,
                "detect_outlier_frames requires quality rows from quality_check.",
                code="uav_evidence_missing",
            )
        blur_min = float(params.get("blur_min", 10.0) or 0.0)
        mean_min = float(params.get("mean_min", 1.0) or 0.0)
        mean_max = float(params.get("mean_max", 254.0) or 255.0)
        include_failed = bool(params.get("include_failed_quality", True))
        outliers: list[dict[str, Any]] = []
        for row in quality_rows:
            reasons: list[str] = []
            blur_score = _optional_number(row.get("blur_score"))
            mean_luma = _optional_number(row.get("mean_luma"))
            if blur_score is None:
                reasons.append("blur_missing")
            elif blur_score < blur_min:
                reasons.append("blur_below_threshold")
            if mean_luma is None:
                reasons.append("mean_luma_missing")
            elif mean_luma < mean_min or mean_luma > mean_max:
                reasons.append("exposure_out_of_range")
            if include_failed and not bool(row.get("passed")):
                reasons.append("quality_check_failed")
            if reasons:
                outliers.append(
                    {
                        "frame_id": str(row.get("frame_id") or ""),
                        "timestamp_ms": row.get("timestamp_ms"),
                        "reasons": sorted(dict.fromkeys(reasons)),
                        "quality": dict(row),
                    }
                )
        uav["quality_outliers"] = outliers
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.detect_outlier_frames.count": len(outliers),
                "uav.detect_outlier_frames.total_quality_rows": len(quality_rows),
            },
            status=CVResultStatus.OK if outliers else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


class UavComputeFrameSimilarityStep(TypedCVMethod):
    name = "_UavComputeFrameSimilarity"
    display_name = "Compute Frame Similarity"
    step_type = "compute_frame_similarity"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Frame sequence context"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Frame similarity"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "neighbor",
                "Neighbor",
                "choice",
                "previous",
                choices=(
                    Choice("previous", "Previous"),
                    Choice("next", "Next"),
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
        uav = _uav_payload(state)
        context = dict(uav.get("sequence_context", {}) or {})
        if int(context.get("frame_count") or 0) < 2:
            return _failure(
                self.step_type,
                "compute_frame_similarity requires at least two frames in sequence_context.",
                code="frame_sequence_missing",
            )
        neighbor = str(params.get("neighbor", "previous") or "previous").strip().lower()
        if neighbor not in {"previous", "next"}:
            return _failure(
                self.step_type,
                "compute_frame_similarity neighbor must be 'previous' or 'next'.",
                code="invalid_uav_action_contract",
            )
        pair = dict(context.get(neighbor, {}) or {})
        if not pair:
            return _failure(
                self.step_type,
                f"compute_frame_similarity requires a {neighbor} frame in sequence_context.",
                code="frame_sequence_missing",
            )
        current = dict(context.get("current", {}) or {})
        neighbor_frame = dict(pair.get("frame", {}) or {})
        metrics = dict(pair.get("pair_metrics", {}) or {})
        if not metrics:
            return _failure(
                self.step_type,
                "compute_frame_similarity requires pair_metrics in sequence_context.",
                code="frame_sequence_missing",
            )
        row = {
            "frame_id": str(current.get("frame_id") or _frame_id(state)),
            "source_ref": str(current.get("source_ref") or ""),
            "neighbor": neighbor,
            "neighbor_frame_id": str(neighbor_frame.get("frame_id") or ""),
            "neighbor_source_ref": str(neighbor_frame.get("source_ref") or ""),
            "timestamp_delta_ms": pair.get("timestamp_delta_ms"),
            "metrics": metrics,
        }
        uav["frame_similarity"] = list(uav.get("frame_similarity") or []) + [row]
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.compute_frame_similarity.mean_absdiff": metrics.get(
                    "mean_absdiff"
                ),
                "uav.compute_frame_similarity.histogram_correlation": metrics.get(
                    "histogram_correlation"
                ),
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavDetectChangesStep(TypedCVMethod):
    name = "_UavDetectChanges"
    display_name = "Detect Changes"
    step_type = "detect_changes"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Frame sequence context"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Change results"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "neighbor",
                "Neighbor",
                "choice",
                "previous",
                choices=(
                    Choice("previous", "Previous"),
                    Choice("next", "Next"),
                ),
            ),
            ParamDef(
                "mean_absdiff_min", "Mean absdiff min", "float", 1.0, 0.0, 255.0, 0.1
            ),
            ParamDef(
                "max_absdiff_min", "Max absdiff min", "float", 1.0, 0.0, 255.0, 1.0
            ),
            ParamDef(
                "histogram_correlation_max",
                "Histogram corr max",
                "float",
                0.99,
                -1.0,
                1.0,
                0.01,
                decimals=3,
            ),
            ParamDef(
                "pixel_absdiff_min",
                "Pixel absdiff min",
                "choice",
                20,
                choices=tuple(
                    Choice(value, str(value)) for value in (1, 5, 10, 20, 40, 80, 160)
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
        uav = _uav_payload(state)
        context = dict(uav.get("sequence_context", {}) or {})
        if int(context.get("frame_count") or 0) < 2:
            return _failure(
                self.step_type,
                "detect_changes requires at least two frames in sequence_context.",
                code="frame_sequence_missing",
            )
        neighbor = str(params.get("neighbor", "previous") or "previous").strip().lower()
        if neighbor not in {"previous", "next"}:
            return _failure(
                self.step_type,
                "detect_changes neighbor must be 'previous' or 'next'.",
                code="invalid_uav_action_contract",
            )
        try:
            mean_min = float(params.get("mean_absdiff_min", 1.0) or 0.0)
            max_min = float(params.get("max_absdiff_min", 1.0) or 0.0)
            hist_max = float(params.get("histogram_correlation_max", 0.99))
            pixel_min = int(params.get("pixel_absdiff_min", 20) or 0)
        except (TypeError, ValueError) as exc:
            return _failure(self.step_type, f"detect_changes params are invalid: {exc}")
        if mean_min < 0.0 or max_min < 0.0:
            return _failure(
                self.step_type,
                "detect_changes absdiff thresholds must be non-negative.",
                code="invalid_uav_action_contract",
            )
        if hist_max < -1.0 or hist_max > 1.0:
            return _failure(
                self.step_type,
                "detect_changes histogram_correlation_max must be in [-1, 1].",
                code="invalid_uav_action_contract",
            )
        if pixel_min not in {1, 5, 10, 20, 40, 80, 160}:
            return _failure(
                self.step_type,
                "detect_changes pixel_absdiff_min must be one of: "
                "1, 5, 10, 20, 40, 80, 160.",
                code="invalid_uav_action_contract",
            )
        pair = dict(context.get(neighbor, {}) or {})
        if not pair:
            return _failure(
                self.step_type,
                f"detect_changes requires a {neighbor} frame in sequence_context.",
                code="frame_sequence_missing",
            )
        metrics = dict(pair.get("pair_metrics", {}) or {})
        if not metrics:
            return _failure(
                self.step_type,
                "detect_changes requires pair_metrics in sequence_context.",
                code="frame_sequence_missing",
            )
        mean_absdiff = _optional_number(metrics.get("mean_absdiff"))
        max_absdiff = _optional_number(metrics.get("max_absdiff"))
        histogram_correlation = _optional_number(metrics.get("histogram_correlation"))
        if mean_absdiff is None or max_absdiff is None or histogram_correlation is None:
            return _failure(
                self.step_type,
                "detect_changes pair_metrics must include finite mean_absdiff, max_absdiff, and histogram_correlation.",
                code="invalid_uav_action_contract",
            )
        changed = (
            mean_absdiff >= mean_min
            and max_absdiff >= max_min
            and histogram_correlation <= hist_max
        )
        current = dict(context.get("current", {}) or {})
        neighbor_frame = dict(pair.get("frame", {}) or {})
        expected_current_ref = str(
            params.get("expected_current_frame_ref") or ""
        ).strip()
        expected_reference_ref = str(
            params.get("expected_reference_frame_ref") or ""
        ).strip()
        current_ref = str(current.get("source_ref") or "")
        reference_ref = str(neighbor_frame.get("source_ref") or "")
        if expected_current_ref and current_ref != expected_current_ref:
            return _failure(
                self.step_type,
                "detect_changes current frame does not match the temporal contract.",
                code="frame_sequence_identity_mismatch",
                details={
                    "expected_current_frame_ref": expected_current_ref,
                    "actual_current_frame_ref": current_ref,
                },
            )
        if expected_reference_ref and reference_ref != expected_reference_ref:
            return _failure(
                self.step_type,
                "detect_changes reference frame does not match the temporal contract.",
                code="frame_sequence_identity_mismatch",
                details={
                    "expected_reference_frame_ref": expected_reference_ref,
                    "actual_reference_frame_ref": reference_ref,
                },
            )
        timestamp_error = _validate_temporal_timestamps(
            current=current,
            reference=neighbor_frame,
            params=params,
        )
        if timestamp_error is not None:
            return _failure(
                self.step_type,
                timestamp_error[0],
                code="frame_time_mismatch",
                details=timestamp_error[1],
            )
        bbox = _change_bbox_for_current_roi(
            dict(
                dict(metrics.get("change_bboxes", {}) or {}).get(str(pixel_min), {})
                or {}
            ),
            uav=uav,
        )
        changed = bool(changed and bbox)
        change_id = (
            f"change:{reference_ref}:{current_ref}"
            if reference_ref and current_ref
            else f"change:{len(list(uav.get('change_results') or [])) + 1:06d}"
        )
        row = {
            "change_id": change_id,
            "frame_id": str(current.get("frame_id") or _frame_id(state)),
            "source_ref": current_ref,
            "neighbor": neighbor,
            "neighbor_frame_id": str(neighbor_frame.get("frame_id") or ""),
            "neighbor_source_ref": reference_ref,
            "reference_frame_id": str(neighbor_frame.get("frame_id") or ""),
            "reference_source_ref": reference_ref,
            "reference_timestamp_ms": neighbor_frame.get("timestamp_ms"),
            "current_timestamp_ms": current.get("timestamp_ms"),
            "timestamp_delta_ms": pair.get("timestamp_delta_ms"),
            "changed": changed,
            "score": mean_absdiff,
            "bbox": bbox,
            "space": "roi_px" if _uav_roi(uav) else "frame_px",
            "thresholds": {
                "mean_absdiff_min": mean_min,
                "max_absdiff_min": max_min,
                "histogram_correlation_max": hist_max,
                "pixel_absdiff_min": pixel_min,
            },
            "metrics": {
                "mean_absdiff": mean_absdiff,
                "max_absdiff": max_absdiff,
                "histogram_correlation": histogram_correlation,
            },
        }
        uav["change_results"] = list(uav.get("change_results") or []) + [row]
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.detect_changes.changed": changed,
                "uav.detect_changes.mean_absdiff": mean_absdiff,
                "uav.detect_changes.histogram_correlation": histogram_correlation,
            },
            status=CVResultStatus.OK if changed else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


class UavFilterBadFramesStep(TypedCVMethod):
    name = "_UavFilterBadFrames"
    display_name = "Filter Bad Frames"
    step_type = "filter_bad_frames"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "Frame quality"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Frame filters"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("filter_failed_quality", "Filter failed quality", "bool", True),
            ParamDef("filter_outliers", "Filter outliers", "bool", True),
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
        quality_rows = _quality_rows(uav)
        if not quality_rows:
            return _failure(
                self.step_type,
                "filter_bad_frames requires quality rows from quality_check.",
                code="uav_evidence_missing",
            )
        outliers_by_frame = {
            str(item.get("frame_id") or ""): list(item.get("reasons") or [])
            for item in list(uav.get("quality_outliers") or [])
            if isinstance(item, dict)
        }
        filter_failed = bool(params.get("filter_failed_quality", True))
        filter_outliers = bool(params.get("filter_outliers", True))
        filters: list[dict[str, Any]] = []
        for row in quality_rows:
            frame_id = str(row.get("frame_id") or "")
            reasons: list[str] = []
            if filter_failed and not bool(row.get("passed")):
                reasons.append("quality_check_failed")
            if filter_outliers:
                reasons.extend(outliers_by_frame.get(frame_id, []))
            reasons = sorted(dict.fromkeys(item for item in reasons if item))
            filters.append(
                {
                    "frame_id": frame_id,
                    "timestamp_ms": row.get("timestamp_ms"),
                    "usable": not reasons,
                    "reasons": reasons,
                    "raw_frame_deleted": False,
                }
            )
        uav["frame_filters"] = filters
        rejected = len([item for item in filters if not bool(item.get("usable"))])
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.filter_bad_frames.total": len(filters),
                "uav.filter_bad_frames.rejected": rejected,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavSelectKeyframesStep(TypedCVMethod):
    name = "_UavSelectKeyframes"
    display_name = "Select Keyframes"
    step_type = "select_keyframes"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "Frame filters"),)
    output_ports = (CVOutputPort("metrics", CVDataKind.METRICS, "Keyframes"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("max_keyframes", "Max keyframes", "int", 1, 1, 1000000, 1),
            ParamDef("require_usable", "Require usable", "bool", True),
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
        quality_rows = _quality_rows(uav)
        if not quality_rows:
            return _failure(
                self.step_type,
                "select_keyframes requires quality rows from quality_check.",
                code="uav_evidence_missing",
            )
        max_keyframes = int(params.get("max_keyframes", 1) or 1)
        if max_keyframes <= 0:
            return _failure(
                self.step_type,
                "select_keyframes max_keyframes must be positive.",
                code="invalid_uav_action_contract",
            )
        require_usable = bool(params.get("require_usable", True))
        filters_by_frame = {
            str(item.get("frame_id") or ""): dict(item)
            for item in list(uav.get("frame_filters") or [])
            if isinstance(item, dict)
        }
        candidates: list[dict[str, Any]] = []
        for row in quality_rows:
            frame_id = str(row.get("frame_id") or "")
            frame_filter = filters_by_frame.get(frame_id, {})
            usable = bool(frame_filter.get("usable", row.get("passed", True)))
            if require_usable and not usable:
                continue
            candidates.append(
                {
                    "frame_id": frame_id,
                    "timestamp_ms": row.get("timestamp_ms"),
                    "score": _keyframe_score(row),
                    "quality": dict(row),
                    "filter": frame_filter,
                }
            )
        candidates.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
        keyframes = candidates[:max_keyframes]
        uav["keyframes"] = keyframes
        return CVResult(
            data={"uav": uav},
            metrics={
                "uav.select_keyframes.count": len(keyframes),
                "uav.select_keyframes.candidates": len(candidates),
            },
            status=CVResultStatus.OK if keyframes else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


__all__ = [
    "UavQualityCheckStep",
    "UavDetectOutlierFramesStep",
    "UavComputeFrameSimilarityStep",
    "UavDetectChangesStep",
    "UavFilterBadFramesStep",
    "UavSelectKeyframesStep",
]
