from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
from PySide6.QtGui import QImage

from ..app_mode import parse_app_mode
from ..industrial.runtime_resources import strip_runtime_resources
from ..methods.core.output_modes import (
    OUTPUT_SELECTION_METADATA_KEY,
    build_output_preview_bundle,
    normalize_output_modes,
)
from ..methods.core.cv_utils import apply_mask_to_image, ensure_mask_uint8, mask_coverage
from ..methods.core.spatial import (
    CVSpatialState,
    FRAME_SOURCE_IDENTITY_DATA_KEY,
    ensure_spatial_state,
    normalize_source_identity,
    remap_detection_items,
    remap_ocr_items,
)
from ..methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVIssue,
    CVResultStatus,
    is_problem_status,
    normalize_issues,
)
from ..utils import get_logger
from ..utils.roi import numpy_mask_to_qimage
from ..utils.contour_preview import build_contour_measurements, build_contours_preview_qimage
from .compiled_values import materialize_compiled_value
from .trace_preview_budget import PreviewTrace
from .compiler import CompiledLinearPlan, compile_pipeline_spec
from .models import PipelineSpec, pipeline_spec_semantic_digest
from .result_binding import (
    build_compiled_result_outcome,
    result_payload_value,
)

logger = get_logger(__name__)


def _publish_runtime_output_selection(
    frame: CVFrame,
    result: Any,
    configured_output_modes: Any,
    *,
    source: str,
    step_id: str,
    step_type: str,
) -> tuple[str, ...]:
    """Record visual-output metadata produced by a successful execution step."""
    if result is None:
        return ()

    if getattr(result, "mask", None) is not None:
        selected = normalize_output_modes(configured_output_modes, default=())
        if not selected:
            selected = ("binary",)
    elif (
        getattr(result, "image", None) is not None
        or getattr(result, "preview_qimg", None) is not None
    ):
        # Image-only steps have an explicit visual result but no mask modes.
        selected = ("cutout",)
    else:
        return ()

    frame.data[OUTPUT_SELECTION_METADATA_KEY] = {
        "selected_output_modes": list(selected),
        "source": str(source or ""),
        "step_id": str(step_id or ""),
        "step_type": str(step_type or ""),
    }
    return selected


def _record_pipeline_issue(
    frame: CVFrame,
    metrics: Dict[str, Any],
    issue: CVIssue,
) -> None:
    frame.add_issue(issue)
    message = str(issue.message or "").strip()
    if message:
        metrics.setdefault("issues", []).append(message)
    metrics.setdefault("cv_issues", []).append(issue.to_data())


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
            # Image data in the CV pipeline is OpenCV BGRA, not Qt RGBA.
            # Convert before assigning the Qt pixel-format contract so the
            # preview cannot swap red and blue channels.
            rgba = cv2.cvtColor(img, cv2.COLOR_BGRA2RGBA)
            h, w = img.shape[:2]
            return QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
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
    active = frame.working_image if isinstance(frame.working_image, np.ndarray) else frame.base_image
    mask = ensure_mask_uint8(frame.mask)
    coverage = mask_coverage(mask)
    if active is None:
        return None, "none", coverage
    if mask is None:
        return active, "active", coverage
    try:
        return apply_mask_to_image(active, mask), "masked", coverage
    except Exception as exc:
        logger.debug("Pipeline engine: failed to apply mask to image; using active image", exc_info=exc)
        return active, "active", coverage


def _frame_generation_state(
    frame: CVFrame,
) -> tuple[int, int, tuple[tuple[str, str], ...]]:
    spatial = ensure_spatial_state(
        frame.data,
        base_image=frame.base_image,
        current_image=frame.working_image,
    )
    return (
        int(spatial.spatial_generation),
        int(spatial.content_generation),
        normalize_source_identity(frame.data),
    )


def _final_payloads_need_base_remap(spatial: CVSpatialState) -> bool:
    if int(getattr(spatial, "spatial_generation", 0) or 0) <= 0:
        return False
    base_shape = tuple(getattr(spatial, "base_shape", ()) or ())
    current_shape = tuple(getattr(spatial, "current_shape", ()) or ())
    if len(base_shape) < 2 or len(current_shape) < 2:
        return False
    return True


def _remap_final_payloads_to_base(frame: CVFrame, metrics: Dict[str, Any]) -> CVFrame:
    try:
        spatial = ensure_spatial_state(
            frame.data,
            base_image=frame.base_image,
            current_image=frame.working_image,
        )
    except Exception as exc:
        logger.debug("Pipeline engine: failed to resolve spatial state for final remap", exc_info=exc)
        failed = frame.clone()
        failed_data = dict(failed.data or {})
        failed_data.pop("payload_spaces", None)
        failed_data["payload_space"] = "unknown"
        failed.data = failed_data
        _record_pipeline_issue(
            failed,
            metrics,
            CVIssue(
                "Final spatial payload remap failed while resolving spatial state.",
                status=CVResultStatus.RUNTIME_ERROR,
                code="spatial_payload_remap_failed",
                source="cv_pipeline",
                details={
                    "stage": "spatial_state",
                    "error_type": type(exc).__name__,
                },
            ),
        )
        metrics["spatial_payloads_remapped_to_base"] = False
        metrics["spatial_payload_space"] = "unknown"
        metrics["spatial_payload_remap_failures"] = ["spatial_state"]
        return failed
    if not _final_payloads_need_base_remap(spatial):
        return frame

    remapped = frame.clone()
    data = dict(remapped.data or {})
    data.pop("payload_space", None)
    data.pop("payload_spaces", None)
    remapped.data = data
    for key in (
        "spatial_payloads_remapped_to_base",
        "spatial_payload_space",
        "spatial_payload_spaces",
        "spatial_payload_remap_failures",
    ):
        metrics.pop(key, None)
    try:
        current_to_base = spatial.current_to_base_transform()
    except Exception as exc:
        logger.debug(
            "Pipeline engine: failed to resolve current-to-base transform",
            exc_info=exc,
        )
        _record_pipeline_issue(
            remapped,
            metrics,
            CVIssue(
                "Final spatial payload remap has no valid reverse transform.",
                status=CVResultStatus.RUNTIME_ERROR,
                code="spatial_payload_remap_failed",
                source="cv_pipeline",
                details={
                    "stage": "reverse_transform",
                    "error_type": type(exc).__name__,
                },
            ),
        )
        metrics["spatial_payloads_remapped_to_base"] = False
        metrics["spatial_payload_space"] = "unknown"
        metrics["spatial_payload_remap_failures"] = ["reverse_transform"]
        data["payload_space"] = "unknown"
        remapped.data = data
        return remapped

    metrics["spatial_generation"] = int(spatial.spatial_generation)
    metrics["spatial_base_shape"] = [int(item) for item in spatial.base_shape]
    metrics["spatial_current_shape"] = [int(item) for item in spatial.current_shape]
    did_remap = False
    payload_spaces: Dict[str, str] = {}
    remap_errors: Dict[str, str] = {}

    def _record_success(payload_kind: str) -> None:
        nonlocal did_remap
        did_remap = True
        payload_spaces[payload_kind] = "base_roi"

    def _record_failure(payload_kind: str, exc: Exception) -> None:
        payload_spaces[payload_kind] = "current"
        remap_errors[payload_kind] = type(exc).__name__

    try:
        if remapped.mask is not None:
            remapped.mask = ensure_mask_uint8(
                spatial.remap_mask_current_to_base(remapped.mask)
            )
            if remapped.mask is None:
                raise ValueError("mask remap returned no payload")
            _record_success("mask")
    except Exception as exc:
        logger.debug("Pipeline engine: failed to remap final mask to base ROI space", exc_info=exc)
        _record_failure("mask", exc)
    try:
        if remapped.contours is not None:
            remapped.contours = spatial.remap_contours_current_to_base(remapped.contours)
            _record_success("contours")
    except Exception as exc:
        logger.debug("Pipeline engine: failed to remap final contours to base ROI space", exc_info=exc)
        _record_failure("contours", exc)
    try:
        if remapped.detections is not None:
            remapped.detections = remap_detection_items(
                remapped.detections,
                current_to_base,
                round_values=True,
            )
            _record_success("detections")
    except Exception as exc:
        logger.debug("Pipeline engine: failed to remap final detections to base ROI space", exc_info=exc)
        _record_failure("detections", exc)
    try:
        if remapped.elements is not None:
            remapped.elements = remap_detection_items(
                remapped.elements,
                current_to_base,
                round_values=True,
            )
            _record_success("elements")
    except Exception as exc:
        logger.debug("Pipeline engine: failed to remap final elements to base ROI space", exc_info=exc)
        _record_failure("elements", exc)

    for key in ("detections", "elements"):
        if data.get(key) is not None:
            payload_kind = f"data.{key}"
            try:
                data[key] = remap_detection_items(
                    data.get(key),
                    current_to_base,
                    round_values=True,
                )
                _record_success(payload_kind)
                metrics[key] = data[key]
            except Exception as exc:
                logger.debug(
                    "Pipeline engine: failed to remap final data[%s] to base ROI space",
                    key,
                    exc_info=exc,
                )
                _record_failure(payload_kind, exc)
    if data.get("ocr_data") is not None:
        try:
            data["ocr_data"] = remap_ocr_items(
                data.get("ocr_data"),
                current_to_base,
                round_values=True,
            )
            _record_success("data.ocr_data")
            metrics["ocr_data"] = data["ocr_data"]
        except Exception as exc:
            logger.debug("Pipeline engine: failed to remap final OCR boxes to base ROI space", exc_info=exc)
            _record_failure("data.ocr_data", exc)
    remapped.data = data

    if payload_spaces:
        ordered_spaces = dict(sorted(payload_spaces.items()))
        data["payload_spaces"] = ordered_spaces
        metrics["spatial_payload_spaces"] = ordered_spaces

    if remap_errors:
        failed_payloads = sorted(remap_errors)
        data["payload_space"] = "mixed" if did_remap else "current"
        metrics["spatial_payloads_remapped_to_base"] = False
        metrics["spatial_payload_space"] = data["payload_space"]
        metrics["spatial_payload_remap_failures"] = failed_payloads
        _record_pipeline_issue(
            remapped,
            metrics,
            CVIssue(
                "Final spatial payload remap failed for: "
                + ", ".join(failed_payloads),
                status=CVResultStatus.RUNTIME_ERROR,
                code="spatial_payload_remap_failed",
                source="cv_pipeline",
                details={
                    "payload_kinds": failed_payloads,
                    "error_types": dict(sorted(remap_errors.items())),
                },
            ),
        )
    elif did_remap:
        data["payload_space"] = "base_roi"
        metrics["spatial_payloads_remapped_to_base"] = True
        metrics["spatial_payload_space"] = "base_roi"

    remapped.data = data
    return remapped


def _finalize_pipeline_frame(
    frame: CVFrame,
    metrics: Dict[str, Any],
    trace: list[dict[str, Any]],
    *,
    allow_preview_fallback: bool = True,
    remap_to_base: bool = True,
) -> CVFrame:
    # Only the outer publication boundary remaps spatial payloads. Nested graph
    # outputs remain in their current frame for downstream operations.
    result_frame = _remap_final_payloads_to_base(frame.clone(), metrics) if remap_to_base else frame.clone()
    result_frame.mask = ensure_mask_uint8(result_frame.mask)
    try:
        if result_frame.contours is not None and "contours_count" not in metrics:
            metrics["contours_count"] = int(len(result_frame.contours))
    except Exception as exc:
        logger.debug("Pipeline engine: failed to infer contours_count from final frame", exc_info=exc)

    preview_qimg = result_frame.preview_qimg
    skip_default_preview = bool(dict(metrics or {}).get("method_flow_no_visible_result"))
    declared = dict(result_frame.data or {}).get("declared_result_kinds")
    if declared is not None and "image" not in declared:
        skip_default_preview = True
    if trace and trace[-1].get("status") == CVResultStatus.OK_EMPTY.value:
        skip_default_preview = True
    if declared is None and bool(metrics.get("spatial_payloads_remapped_to_base")) and result_frame.mask is not None and not skip_default_preview:
        preview_qimg = _output_mode_preview_qimage(
            result_frame.base_image,
            result_frame.mask,
            "auto",
        )
    if preview_qimg is None and trace and not skip_default_preview and allow_preview_fallback:
        try:
            preview_qimg = trace[-1].get("qimg")
        except Exception as exc:
            logger.debug("Pipeline engine: failed to read preview image from execution trace", exc_info=exc)
            preview_qimg = None
    if preview_qimg is None and not skip_default_preview and allow_preview_fallback:
        preview_qimg = _numpy_image_to_qimage(
            result_frame.working_image if result_frame.working_image is not None else result_frame.base_image
        )
    result_frame.preview_qimg = preview_qimg
    for issue in normalize_issues(dict(metrics or {}).get("cv_issues")):
        result_frame.add_issue(issue)
    result_frame.metrics = dict(metrics or {})
    result_frame.metrics["cv_status"] = result_frame.normalized_status().value
    issue_data = result_frame.issue_data()
    if issue_data:
        result_frame.metrics["cv_issues"] = issue_data
    return result_frame


def _finalize_compiled_pipeline_frame(
    frame: CVFrame,
    metrics: Dict[str, Any],
    trace: list[dict[str, Any]],
    plan: CompiledLinearPlan,
    *,
    producer_results: Dict[str, Any] | None = None,
    producer_statuses: Dict[str, str] | None = None,
) -> CVFrame:
    result_frame = _finalize_pipeline_frame(frame, metrics, trace)
    result_binding = plan.result_binding
    values_by_sink_port = {}
    results = dict(producer_results or {})
    for payload_binding in result_binding.payloads:
        values_by_sink_port[payload_binding.key] = result_payload_value(
            results.get(payload_binding.producer_id),
            port=payload_binding.producer_port,
            kind=payload_binding.kind,
        )
    result_frame.metrics["compiled_result_binding"] = (
        result_binding.to_dict()
    )
    # Preserve the compiler-selected producer values for typed verification.
    # The final working image may have advanced beyond its declared producer.
    result_frame.artifacts["compiled_result_values"] = dict(values_by_sink_port)
    result_frame.metrics["compiled_result_outcome"] = (
        build_compiled_result_outcome(
            result_binding,
            values_by_sink_port=values_by_sink_port,
            producer_statuses=producer_statuses,
            overall_status=result_frame.normalized_status().value,
        )
    )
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
    compiled_plan: CompiledLinearPlan | None = None,
    checkpoint=None,
    python_executable: str | None = None,
    allow_custom_execution: bool | None = None,
) -> Tuple[CVFrame, list[dict[str, Any]]]:
    state_frame = frame.clone()
    if state_frame.base_image is None:
        state_frame.base_image = state_frame.working_image

    metrics: Dict[str, Any] = dict(state_frame.metrics or {})
    metrics.setdefault("pipeline_steps", [])
    metrics.pop("pipeline_source_identity", None)
    source_identity = dict(state_frame.data or {}).get(
        FRAME_SOURCE_IDENTITY_DATA_KEY
    )
    if isinstance(source_identity, dict):
        metrics["pipeline_source_identity"] = dict(source_identity)
    else:
        normalized_source_identity = normalize_source_identity(
            state_frame.data
        )
        if normalized_source_identity:
            metrics["pipeline_source_identity"] = dict(
                normalized_source_identity
            )
    trace: list[dict[str, Any]] = PreviewTrace()
    plan = compiled_plan or compile_pipeline_spec(spec)
    if compiled_plan is not None and (
        plan.authoring_spec_id != str(spec.spec_id or "")
        or plan.authoring_semantic_revision != int(spec.revision.semantic)
        or plan.authoring_semantic_digest
        != pipeline_spec_semantic_digest(spec)
        or plan.cv_mode != parse_app_mode(spec.cv_mode).value
    ):
        raise ValueError(
            "Compiled linear plan does not match the supplied PipelineSpec."
        )
    metrics.update(
        {
            "compiled_plan_schema_version": plan.plan_schema_version,
            "compiled_plan_digest": plan.plan_digest,
            "compiled_authoring_semantic_digest": (
                plan.authoring_semantic_digest
            ),
        }
    )
    if not plan.compatible:
        _record_pipeline_issue(
            state_frame,
            metrics,
            CVIssue(
                plan.issue_message,
                status=CVResultStatus.USER_CONFIG_ERROR,
                code=plan.issue_code,
                source="linear_pipeline",
                details=materialize_compiled_value(plan.issue_details),
            ),
        )
        metrics["pipeline_stop_reason"] = plan.issue_code
        return (
            _finalize_compiled_pipeline_frame(
                state_frame,
                metrics,
                trace,
                plan,
            ),
            trace,
        )

    logger.debug(
        "Pipeline.run: start",
        extra={
            "extra_data": {
                "steps_total": plan.authored_step_count,
                "roi_shape": getattr(state_frame.base_image, "shape", None),
                "roi_dtype": str(getattr(state_frame.base_image, "dtype", "")),
            }
        },
    )

    producer_results: Dict[str, Any] = {}
    producer_statuses: Dict[str, str] = {}
    for step in plan.operations:
        if checkpoint is not None:
            checkpoint()
        idx = step.authoring_index
        step_type = step.step_type
        method = step.implementation
        params = materialize_compiled_value(step.canonical_params)
        configured_output_modes = (
            normalize_output_modes(params.get("output_mode"), default=())
            if "output_mode" in params
            else ()
        )
        effective_output_modes: tuple[str, ...] = ()
        active_input = state_frame.working_image
        img_in, img_in_kind, coverage = _get_effective_img(state_frame)
        if active_input is not None and state_frame.mask is not None and (
            img_in_kind != "masked" or img_in is active_input
        ):
            _record_pipeline_issue(
                state_frame,
                metrics,
                CVIssue(
                    f"Step {step_type} skipped: mask could not be applied",
                    status=CVResultStatus.RUNTIME_ERROR,
                    code="mask_apply_failed",
                    source=str(step_type or ""),
                    details={"step_id": str(step.id or "")},
                ),
            )
            metrics["pipeline_stop_reason"] = "mask_apply_failed"
            break
        if img_in is None:
            message = f"Step {step_type} skipped: no input image"
            metrics.setdefault("warnings", []).append(message)
            _record_pipeline_issue(
                state_frame,
                metrics,
                CVIssue(
                    message,
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="no_input_image",
                    source=str(step_type or ""),
                    details={"step_id": str(step.id or "")},
                ),
            )
            metrics["pipeline_stop_reason"] = "no_input_image"
            break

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
        stop_reason = ""
        result = None
        step_status = CVResultStatus.OK
        step_issues: list[dict[str, Any]] = []
        generation_before = _frame_generation_state(state_frame)

        if method is not None:
            step_frame = state_frame.with_working_image(img_in)
            try:
                from ..programmable.runtime_selection import selected_cv_python

                result = method.run_node_result(
                    step_frame,
                    params,
                    context=CVExecutionContext(
                        mode=CVExecutionMode.PIPELINE,
                        panel=panel,
                        step_id=str(step.id or ""),
                        step_type=step_type,
                        checkpoint=checkpoint,
                        allow_custom_execution=(bool(getattr(panel, "_allow_custom_execution", False))
                                                if allow_custom_execution is None else allow_custom_execution is True),
                        allow_python_code_preview=bool(getattr(panel, "_allow_python_code_preview", False)),
                        python_executable=(
                            selected_cv_python(panel=panel, python_executable=python_executable)
                            if step_type == "python_code" else None
                        ),
                    ),
                )
            except Exception as exc:
                message = f"Step {step_type} error: {exc}"
                logger.warning(
                    "Pipeline.run: step error",
                    extra={"extra_data": {"idx": idx, "type": step_type, "error": str(exc)}},
                )
                metrics.setdefault("warnings", []).append(message)
                issue = CVIssue(
                    message,
                    status=CVResultStatus.RUNTIME_ERROR,
                    code="step_runtime_error",
                    source=str(step_type or ""),
                    details={
                        "step_id": str(step.id or ""),
                        "exception_type": type(exc).__name__,
                    },
                )
                _record_pipeline_issue(state_frame, metrics, issue)
                step_status = issue.normalized_status()
                step_issues = [issue.to_data()]
                result = None
                stop_after_step = True
                stop_reason = "step_runtime_error"

            if result is not None:
                if any(binding.producer_id == step.id for binding in plan.result_binding.payloads):
                    producer_results[step.id] = result
                step_status = result.normalized_status()
                step_issues = [issue.to_data() for issue in result.normalized_issues()]
                if result.mask is not None:
                    result.mask = ensure_mask_uint8(result.mask)
                next_frame = step_frame.apply_result(result, merge_metrics=False)
                next_frame.base_image = state_frame.base_image
                state_frame = next_frame

                effective_output_modes = _publish_runtime_output_selection(
                    state_frame,
                    result,
                    configured_output_modes,
                    source="linear_pipeline_step",
                    step_id=str(step.id or ""),
                    step_type=step_type,
                )

                if result.metrics:
                    metrics.update({f"{step_type}.{key}": value for key, value in result.metrics.items()})
                    if step_type in {"text_ocr", "omniparser", "yolo_seg"}:
                        metrics.update(dict(result.metrics))
                if result.data:
                    metrics.update(strip_runtime_resources(result.data))
                if step_issues:
                    metrics.setdefault("cv_issues", []).extend(step_issues)
                    for issue in result.normalized_issues():
                        if issue.message:
                            metrics.setdefault("issues", []).append(issue.message)
                if result.text is not None:
                    metrics["text"] = result.text
                if result.elements is not None:
                    metrics["elements"] = result.elements
                if result.detections is not None:
                    metrics["detections"] = result.detections

                if is_problem_status(step_status):
                    stop_after_step = True
                    stop_reason = "step_failed"
                if bool(getattr(result, "stop_pipeline", False)):
                    stop_after_step = True
                    stop_reason = str(
                        getattr(result, "stop_reason", "")
                        or "step_requested_stop"
                    )
        else:
            message = f"Unknown step: {step_type}"
            metrics.setdefault("warnings", []).append(message)
            issue = CVIssue(
                message,
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="unknown_step",
                source=str(step_type or ""),
                details={"step_id": str(step.id or "")},
            )
            _record_pipeline_issue(state_frame, metrics, issue)
            step_status = issue.normalized_status()
            step_issues = [issue.to_data()]
            stop_after_step = True
            stop_reason = "unknown_step"

        dt_ms = (time.perf_counter() - t0) * 1000
        generation_after = _frame_generation_state(state_frame)
        transition_evidence = {
            "spatial_generation_before": generation_before[0],
            "spatial_generation_after": generation_after[0],
            "content_generation_before": generation_before[1],
            "content_generation_after": generation_after[1],
            "source_identity_stable": generation_before[2]
            == generation_after[2],
        }
        producer_statuses[step.id] = step_status.value
        out_mask = ensure_mask_uint8(state_frame.mask)
        out_coverage = mask_coverage(out_mask)
        out_contours = state_frame.contours
        descriptor_family = step.descriptor_family
        descriptor_changes_geometry = step.spatial_behavior.changes_geometry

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
                "family": descriptor_family,
                "changes_geometry": descriptor_changes_geometry,
                "ms": round(dt_ms, 2),
                "img_in_kind": img_in_kind,
                "mask_in_cov": round(float(coverage), 4),
                "mask_out_cov": round(float(out_coverage), 4),
                "status": step_status.value,
                "issues": step_issues,
                "stop_pipeline": bool(stop_after_step),
                "stop_reason": stop_reason,
                "output_modes": list(effective_output_modes),
                **transition_evidence,
            }
        )

        step_preview = None
        if result is not None and result.preview_qimg is not None:
            step_preview = result.preview_qimg
        if step_preview is None and result is not None and result.image is not None:
            step_preview = _numpy_image_to_qimage(result.image)
        if step_preview is None and not bool(getattr(result, "replace_derived_payloads", False)):
            step_preview = _output_mode_preview_qimage(
                img_in,
                out_mask,
                params.get("output_mode", ("binary",)),
            )

        # Keep the full final preview separate from the bounded history.
        state_frame.preview_qimg = (
            getattr(result, "preview_qimg", None)
            if step_status == CVResultStatus.OK_EMPTY
            else step_preview
        )
        contour_materials = []
        if result is not None and result.contours is not None:
            contour_preview = (result.preview_qimg if step_type == "contours_detect"
                               else build_contours_preview_qimage(result.contours, reference_image=img_in))
            measurements = build_contour_measurements(result.contours)
            contour_materials.append({
                "port_key": "contours", "label": "contours", "kind": "contours", "available": True,
                "summary": f"contours count={measurements['total_count']}",
                "preview_qimg": contour_preview, "table": measurements,
            })
            # The thumbnail must depict this step's output geometry, even when
            # an upstream mask remains the selected final image material.
            step_preview = contour_preview
        trace.append(
            {
                "idx": idx,
                "id": step.id,
                "type": step_type,
                "family": descriptor_family,
                "changes_geometry": descriptor_changes_geometry,
                "io": step.io_signature,
                "img_in_kind": img_in_kind,
                "ms": round(dt_ms, 2),
                # A small object on a large frame must not read as an empty mask.
                "mask_cov": round(float(out_coverage), 4) or float(f"{out_coverage:.1g}"),
                "status": step_status.value,
                "issues": step_issues,
                "stop_pipeline": bool(stop_after_step),
                "stop_reason": stop_reason,
                "output_modes": list(effective_output_modes),
                "compat_warnings": list(step.compatibility_warnings),
                "compat_adapters": list(step.compatibility_adapters),
                "compat_notes": list(step.compatibility_notes),
                **transition_evidence,
                "qimg": step_preview,
                **({"output_payloads": contour_materials} if contour_materials else {}),
            }
        )

        if stop_after_step:
            break

    return (
        _finalize_compiled_pipeline_frame(
            state_frame,
            metrics,
            trace,
            plan,
            producer_results=producer_results,
            producer_statuses=producer_statuses,
        ),
        trace,
    )


