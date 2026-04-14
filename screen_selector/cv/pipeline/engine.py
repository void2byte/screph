from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
from PySide6.QtGui import QImage

from ..methods.core.output_modes import build_output_preview_bundle
from ..methods.core.cv_utils import apply_mask_to_image, ensure_mask_uint8, mask_coverage
from ..methods.core.registry import get_method_by_step_type
from ..methods.core.types import CVExecutionContext, CVExecutionMode, CVFrame
from ..utils import get_logger
from ..utils.roi import numpy_mask_to_qimage
from .compatibility import analyze_pipeline_spec
from .models import PipelineSpec, StepSpec
from .registry import merge_params_with_defaults

logger = get_logger(__name__)


def _numpy_image_to_qimage(img: Any) -> Optional[QImage]:
    if img is None or not isinstance(img, np.ndarray) or img.size == 0:
        return None
    try:
        if img.ndim == 2:
            rgb = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
            h, w = rgb.shape[:2]
            return QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
        if img.ndim == 3 and img.shape[2] == 3:
            rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            return QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
        if img.ndim == 3 and img.shape[2] == 4:
            h, w = img.shape[:2]
            return QImage(img.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    except Exception as exc:
        logger.debug("Pipeline engine: failed to convert numpy image to QImage", exc_info=exc)
        return None
    return None


def _output_mode_preview_qimage(img_in: Any, mask: Any, output_mode: Any) -> Optional[QImage]:
    fallback_preview = None
    mask_uint8 = ensure_mask_uint8(mask)
    if mask_uint8 is None:
        fallback_preview = _numpy_image_to_qimage(img_in)
    else:
        fallback_preview = numpy_mask_to_qimage(mask_uint8)
    preview, _tiles = build_output_preview_bundle(
        img_in,
        mask_uint8,
        output_mode,
        fallback_preview=fallback_preview,
    )
    return preview


def _get_effective_img(frame: CVFrame) -> Tuple[Optional[np.ndarray], str, float]:
    base = frame.base_image if isinstance(frame.base_image, np.ndarray) else frame.working_image
    mask = ensure_mask_uint8(frame.mask)
    coverage = mask_coverage(mask)
    if base is None:
        return None, "none", coverage
    if mask is None or coverage <= 0.0:
        return base, "base", coverage
    try:
        return apply_mask_to_image(base, mask), "masked", coverage
    except Exception as exc:
        logger.debug("Pipeline engine: failed to apply mask to image; using base image", exc_info=exc)
        return base, "base", coverage


def _finalize_pipeline_frame(frame: CVFrame, metrics: Dict[str, Any], trace: list[dict[str, Any]]) -> CVFrame:
    result_frame = frame.clone()
    result_frame.mask = ensure_mask_uint8(result_frame.mask)
    try:
        if result_frame.contours is not None and "contours_count" not in metrics:
            metrics["contours_count"] = int(len(result_frame.contours))
    except Exception as exc:
        logger.debug("Pipeline engine: failed to infer contours_count from final frame", exc_info=exc)

    preview_qimg = None
    skip_default_preview = bool(dict(metrics or {}).get("method_flow_no_visible_result"))
    if trace and not skip_default_preview:
        try:
            preview_qimg = trace[-1].get("qimg")
        except Exception as exc:
            logger.debug("Pipeline engine: failed to read preview image from runtime trace", exc_info=exc)
            preview_qimg = None
    if preview_qimg is None and not skip_default_preview:
        preview_qimg = _numpy_image_to_qimage(
            result_frame.working_image if result_frame.working_image is not None else result_frame.base_image
        )
    result_frame.preview_qimg = preview_qimg
    result_frame.metrics = dict(metrics or {})
    return result_frame


def run_pipeline_on_frame(
    frame: CVFrame,
    spec: PipelineSpec,
    *,
    panel=None,
) -> CVFrame:
    final_frame, _trace = run_pipeline_on_frame_traced(frame, spec, panel=panel)
    return final_frame


def run_pipeline_on_frame_traced(
    frame: CVFrame,
    spec: PipelineSpec,
    *,
    panel=None,
) -> Tuple[CVFrame, list[dict[str, Any]]]:
    state_frame = frame.clone()
    if state_frame.base_image is None:
        state_frame.base_image = state_frame.working_image

    metrics: Dict[str, Any] = dict(state_frame.metrics or {})
    metrics.setdefault("pipeline_steps", [])
    trace: list[dict[str, Any]] = []
    compatibility_reports = analyze_pipeline_spec(spec)
    for report in compatibility_reports.values():
        if report.enabled and report.issues:
            for issue in report.issues:
                metrics.setdefault("warnings", []).append(
                    f"{report.step_type}: {issue}"
                )

    enabled_steps = [
        step
        for step in (spec.steps or [])
        if isinstance(step, StepSpec) and bool(getattr(step, "enabled", True))
    ]
    last_enabled_id = str(enabled_steps[-1].id) if enabled_steps else ""

    logger.debug(
        "Pipeline.run: start",
        extra={
            "extra_data": {
                "steps_total": len(spec.steps or []),
                "roi_shape": getattr(state_frame.base_image, "shape", None),
                "roi_dtype": str(getattr(state_frame.base_image, "dtype", "")),
            }
        },
    )

    for idx, step in enumerate((spec.steps or []), start=1):
        if not isinstance(step, StepSpec) or not step.enabled:
            continue

        step_type = str(step.type or "").strip()
        if not step_type:
            continue
        report = compatibility_reports.get(str(getattr(step, "id", "") or ""))

        params = merge_params_with_defaults(step_type, dict(step.params or {}))
        img_in, img_in_kind, coverage = _get_effective_img(state_frame)
        if img_in is None:
            metrics.setdefault("warnings", []).append(
                f"Step {step_type} skipped: no input image"
            )
            continue

        logger.debug(
            "Pipeline.run: step",
            extra={
                "extra_data": {
                    "idx": idx,
                    "id": step.id,
                    "type": step_type,
                    "img_in_kind": img_in_kind,
                    "img_in_shape": getattr(img_in, "shape", None),
                    "img_in_dtype": str(getattr(img_in, "dtype", "")),
                    "mask_present": state_frame.mask is not None,
                    "mask_cov": round(float(coverage), 4),
                }
            },
        )

        t0 = time.perf_counter()
        stop_after_step = False
        method = get_method_by_step_type(step_type)
        descriptor = method.get_descriptor() if method is not None else None
        result = None

        if method is not None:
            step_frame = state_frame.with_working_image(img_in)
            try:
                result = method.run_node_result(
                    step_frame,
                    params,
                    context=CVExecutionContext(
                        mode=CVExecutionMode.PIPELINE,
                        panel=panel,
                        step_id=str(step.id or ""),
                        step_type=step_type,
                    ),
                )
            except Exception as exc:
                logger.warning(
                    "Pipeline.run: step error",
                    extra={"extra_data": {"idx": idx, "type": step_type, "error": str(exc)}},
                )
                metrics.setdefault("warnings", []).append(f"Step {step_type} error: {exc}")
                result = None

            if result is not None:
                if result.mask is not None:
                    result.mask = ensure_mask_uint8(result.mask)
                next_frame = step_frame.apply_result(result, merge_metrics=False)
                next_frame.base_image = state_frame.base_image
                state_frame = next_frame

                if result.metrics:
                    metrics.update({f"{step_type}.{key}": value for key, value in result.metrics.items()})
                    if step_type in {"text_ocr", "omniparser", "yolo_seg"}:
                        metrics.update(dict(result.metrics))
                if result.data:
                    metrics.update(dict(result.data))
                if result.text is not None:
                    metrics["text"] = result.text
                if result.elements is not None:
                    metrics["elements"] = result.elements
                if result.detections is not None:
                    metrics["detections"] = result.detections

                if descriptor is not None and descriptor.terminal_in_pipeline:
                    if last_enabled_id and str(step.id) != last_enabled_id:
                        metrics.setdefault("warnings", []).append(
                            f"{step_type} step should be last in pipeline"
                        )
                        stop_after_step = True
        else:
            metrics.setdefault("warnings", []).append(f"Unknown step: {step_type}")

        dt_ms = (time.perf_counter() - t0) * 1000
        out_mask = ensure_mask_uint8(state_frame.mask)
        out_coverage = mask_coverage(out_mask)
        out_contours = state_frame.contours

        logger.debug(
            "Pipeline.run: step_done",
            extra={
                "extra_data": {
                    "idx": idx,
                    "id": step.id,
                    "type": step_type,
                    "ms": round(dt_ms, 2),
                    "mask_out_shape": getattr(out_mask, "shape", None) if out_mask is not None else None,
                    "mask_out_dtype": str(getattr(out_mask, "dtype", "")) if out_mask is not None else "",
                    "mask_out_cov": round(float(out_coverage), 4),
                    "contours_out": len(out_contours) if isinstance(out_contours, list) else None,
                }
            },
        )

        metrics["pipeline_steps"].append(
            {
                "id": step.id,
                "type": step_type,
                "family": str(getattr(getattr(descriptor, "family", ""), "value", getattr(descriptor, "family", "")) or ""),
                "ms": round(dt_ms, 2),
                "img_in_kind": img_in_kind,
                "mask_in_cov": round(float(coverage), 4),
                "mask_out_cov": round(float(out_coverage), 4),
            }
        )

        step_preview = None
        if result is not None and result.preview_qimg is not None:
            step_preview = result.preview_qimg
        if step_preview is None:
            step_preview = _output_mode_preview_qimage(
                img_in,
                out_mask,
                params.get("output_mode", ("binary",)),
            )

        trace.append(
            {
                "idx": idx,
                "id": step.id,
                "type": step_type,
                "family": str(getattr(getattr(descriptor, "family", ""), "value", getattr(descriptor, "family", "")) or ""),
                "io": method.get_io_signature() if method is not None else "",
                "img_in_kind": img_in_kind,
                "ms": round(dt_ms, 2),
                "mask_cov": round(float(out_coverage), 4),
                "compat_warnings": list(getattr(report, "warnings", []) or []),
                "compat_adapters": list(getattr(report, "adapters", []) or []),
                "compat_notes": list(getattr(report, "notes", []) or []),
                "qimg": step_preview,
            }
        )

        if stop_after_step:
            break

    return _finalize_pipeline_frame(state_frame, metrics, trace), trace


def run_pipeline_on_roi(
    roi_img: np.ndarray,
    spec: PipelineSpec,
) -> Tuple[Optional[np.ndarray], Any, Dict[str, Any], Optional[QImage]]:
    final_frame, _trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(roi_img),
        spec,
        panel=None,
    )
    return final_frame.mask, final_frame.contours, dict(final_frame.metrics or {}), final_frame.preview_qimg


def run_pipeline_on_roi_traced(
    roi_img: np.ndarray,
    spec: PipelineSpec,
    *,
    panel=None,
) -> Tuple[Optional[np.ndarray], Any, Dict[str, Any], Optional[QImage], list[dict[str, Any]]]:
    final_frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(roi_img),
        spec,
        panel=panel,
    )
    return (
        final_frame.mask,
        final_frame.contours,
        dict(final_frame.metrics or {}),
        final_frame.preview_qimg,
        trace,
    )
