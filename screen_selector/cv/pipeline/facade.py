from __future__ import annotations

from typing import Any, Callable, Dict, Optional

import numpy as np

from ..methods.core.types import CVFrame, CVIssue, CVResultStatus
from ..utils import get_logger
from .engine import run_pipeline_on_frame_traced
from .models import PipelineSpec
from .persistence import load_pipeline_spec

logger = get_logger(__name__)


def _publish_status_metrics(frame: CVFrame) -> CVFrame:
    frame.metrics = frame.metrics_with_status()
    return frame


def _get_active_method_flow_graph(panel):
    try:
        editor = getattr(panel, "pipeline_editor", None)
        if editor is None:
            return None
        selector = getattr(editor, "is_advanced_runtime_selected", None)
        getter = getattr(editor, "get_runtime_graph_spec", None)
        if callable(selector) and callable(getter) and bool(selector()):
            return getter()
    except Exception as exc:
        logger.debug(
            "Pipeline facade: failed to resolve active method-flow graph", exc_info=exc
        )
        return None
    return None


def _run_active_method_flow_frame(
    panel,
    base_frame: CVFrame,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[Optional[CVFrame], Optional[list[dict[str, Any]]]]:
    graph_spec = _get_active_method_flow_graph(panel)
    if graph_spec is None:
        return None, None

    return _run_method_flow_spec_frame(panel, base_frame, graph_spec, checkpoint=checkpoint)


def _run_method_flow_spec_frame(
    panel,
    base_frame: CVFrame,
    graph_spec,
    *,
    compiled_plan=None,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[Optional[CVFrame], Optional[list[dict[str, Any]]]]:

    from .method_graph_ui.adapters import graph_spec_to_pipeline_spec
    from .method_graph_ui.graph_runtime import (
        _analyze_method_flow_runtime_with_plan,
        analyze_method_flow_runtime,
        run_method_flow_on_frame_traced,
    )

    runtime = (
        _analyze_method_flow_runtime_with_plan(
            graph_spec,
            compiled_plan,
            frame=base_frame,
        )
        if compiled_plan is not None
        else analyze_method_flow_runtime(graph_spec, frame=base_frame)
    )
    if runtime.executable:
        result, trace = run_method_flow_on_frame_traced(
            base_frame,
            graph_spec,
            panel=panel,
            compiled_plan=compiled_plan,
            checkpoint=checkpoint,
        )
        return result, trace

    conversion = graph_spec_to_pipeline_spec(graph_spec)

    error_frame = base_frame.clone()
    warnings = list(runtime.warnings or [])
    if conversion.compatible and conversion.spec is not None:
        warnings.append(
            "The processing graph can be exported to the processing chain, but automatic runtime fallback is disabled. Use explicit export/apply to the processing chain."
        )
    error_frame.metrics = {
        "error": "The processing graph cannot be executed directly.",
        "issues": list(runtime.issues or []),
        "warnings": warnings,
        "runtime": "advanced_method_flow",
        "linear_export_available": bool(
            conversion.compatible and conversion.spec is not None
        ),
    }
    error_frame.add_issue(
        CVIssue(
            "The processing graph cannot be executed directly.",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="method_flow_not_executable",
            source="advanced_method_flow",
            details={"issues": list(runtime.issues or [])},
        )
    )
    return _publish_status_metrics(error_frame), []


def run_pipeline_frame(
    panel,
    roi_img: np.ndarray,
    spec: Optional[PipelineSpec] = None,
    *,
    force_save: bool = False,
    point_prompt: Optional[tuple[int, int]] = None,
    method_flow_spec: Any = None,
    runtime_mode: str = "",
    input_identity: Dict[str, Any] | None = None,
    compiled_plan: Any = None,
    compiled_graph_plan: Any = None,
    checkpoint: Callable[[], None] | None = None,
    python_executable: str | None = None,
    allow_custom_execution: bool | None = None,
    calibration_source: Dict[str, Any] | None = None,
) -> CVFrame:
    """Primary typed runtime entrypoint for Pipeline mode."""
    if checkpoint is not None:
        checkpoint()
    result = CVFrame.from_roi_image(
        roi_img,
        source_identity=input_identity,
    )
    if calibration_source is not None:
        from camera_calibration.domain.binding import SourceBinding
        result.data["calibration_source"] = SourceBinding.from_dict(calibration_source).to_dict()
    if point_prompt is not None:
        try:
            result.set_point_prompt(int(point_prompt[0]), int(point_prompt[1]))
        except Exception as exc:
            logger.debug(
                "Pipeline facade: failed to set point prompt on pipeline frame",
                exc_info=exc,
            )
    try:
        try:
            setattr(panel, "_pipeline_step_previews", [])
        except Exception as exc:
            logger.debug(
                "Pipeline facade: failed to reset pipeline step previews cache",
                exc_info=exc,
            )

        runtime_mode = str(runtime_mode or "")
        if not runtime_mode:
            try:
                editor = getattr(panel, "pipeline_editor", None)
                getter = getattr(editor, "get_runtime_mode_key", None)
                runtime_mode = str(getter() or "") if callable(getter) else ""
            except Exception as exc:
                logger.debug(
                    "Pipeline facade: failed to resolve pipeline runtime mode key",
                    exc_info=exc,
                )
                runtime_mode = ""

        if method_flow_spec is not None:
            method_flow_result, method_flow_trace = _run_method_flow_spec_frame(
                panel,
                result,
                method_flow_spec,
                compiled_plan=compiled_graph_plan,
                checkpoint=checkpoint,
            )
            if checkpoint is not None:
                checkpoint()
            if method_flow_result is not None:
                logger.info(
                    "Pipeline facade: runtime=%s force_save=%s path=advanced_method_flow executable=%s",
                    runtime_mode or "advanced",
                    force_save,
                    True,
                )
                try:
                    setattr(panel, "_pipeline_step_previews", method_flow_trace or [])
                    setattr(panel, "_pipeline_frame", method_flow_result)
                except Exception as exc:
                    logger.debug(
                        "Pipeline facade: failed to cache method-flow runtime artifacts on panel",
                        exc_info=exc,
                    )
                return _publish_status_metrics(method_flow_result)
        elif spec is None:
            method_flow_result, method_flow_trace = _run_active_method_flow_frame(
                panel, result, checkpoint=checkpoint
            )
            if checkpoint is not None:
                checkpoint()
            if method_flow_result is not None:
                logger.info(
                    "Pipeline facade: runtime=%s force_save=%s path=advanced_method_flow executable=%s",
                    runtime_mode or "advanced",
                    force_save,
                    True,
                )
                try:
                    setattr(panel, "_pipeline_step_previews", method_flow_trace or [])
                    setattr(panel, "_pipeline_frame", method_flow_result)
                except Exception as exc:
                    logger.debug(
                        "Pipeline facade: failed to cache method-flow runtime artifacts on panel",
                        exc_info=exc,
                    )
                return _publish_status_metrics(method_flow_result)

        effective_spec = spec
        if effective_spec is None:
            try:
                editor = getattr(panel, "pipeline_editor", None)
                if editor is not None and hasattr(editor, "get_spec"):
                    effective_spec = editor.get_spec()
            except Exception as exc:
                logger.debug(
                    "Pipeline facade: failed to read linear pipeline spec from editor",
                    exc_info=exc,
                )
                effective_spec = None
        if effective_spec is None:
            effective_spec = load_pipeline_spec(panel)

        if not effective_spec.steps:
            logger.warning(
                "Pipeline facade: runtime=%s force_save=%s path=linear_pipeline steps=0",
                runtime_mode or "linear",
                force_save,
            )
            result.metrics = {
                "error": "Pipeline is empty",
                "runtime": runtime_mode or "linear_pipeline",
            }
            result.add_issue(
                CVIssue(
                    "Pipeline is empty",
                    status=CVResultStatus.USER_CONFIG_ERROR,
                    code="empty_pipeline",
                    source=runtime_mode or "linear_pipeline",
                )
            )
            return _publish_status_metrics(result)

        logger.info(
            "Pipeline facade: runtime=%s force_save=%s path=linear_pipeline steps=%s",
            runtime_mode or "linear",
            force_save,
            len(effective_spec.steps),
        )

        result, trace = run_pipeline_on_frame_traced(
            result,
            effective_spec,
            panel=panel,
            compiled_plan=compiled_plan,
            checkpoint=checkpoint,
            python_executable=python_executable,
            allow_custom_execution=allow_custom_execution,
        )
        if checkpoint is not None:
            checkpoint()
        result.metrics["runtime"] = runtime_mode or "linear_pipeline"
        try:
            setattr(panel, "_pipeline_step_previews", trace or [])
            setattr(panel, "_pipeline_frame", result)
        except Exception as exc:
            logger.debug(
                "Pipeline facade: failed to cache linear pipeline runtime artifacts on panel",
                exc_info=exc,
            )
        return _publish_status_metrics(result)
    except Exception as exc:
        # Cancellation/deadlines belong to the caller, not a CV error result.
        if checkpoint is not None:
            checkpoint()
        logger.exception(
            "Pipeline facade: runtime execution failed (advanced_selected=%s)",
            method_flow_spec is not None
            or _get_active_method_flow_graph(panel) is not None,
        )
        result.metrics = {"error": str(exc)}
        result.add_issue(
            CVIssue(
                str(exc),
                status=CVResultStatus.RUNTIME_ERROR,
                code="pipeline_runtime_failed",
                source="pipeline_facade",
                details={"exception_type": type(exc).__name__},
            )
        )
        return _publish_status_metrics(result)
