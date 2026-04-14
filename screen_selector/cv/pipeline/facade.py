from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from .auto_tune import auto_tune_pipeline
from ..methods.core.types import CVFrame
from ..utils import get_logger
from .engine import run_pipeline_on_frame_traced
from .models import PipelineSpec
from .persistence import load_pipeline_spec, save_pipeline_spec

logger = get_logger(__name__)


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
        logger.debug("Pipeline facade: failed to resolve active method-flow graph", exc_info=exc)
        return None
    return None


def _run_active_method_flow_frame(
    panel,
    base_frame: CVFrame,
) -> tuple[Optional[CVFrame], Optional[list[dict[str, Any]]]]:
    graph_spec = _get_active_method_flow_graph(panel)
    if graph_spec is None:
        return None, None

    from .method_graph_ui.adapters import graph_spec_to_pipeline_spec
    from .method_graph_ui.graph_runtime import (
        analyze_method_flow_runtime,
        run_method_flow_on_frame_traced,
    )

    runtime = analyze_method_flow_runtime(graph_spec, frame=base_frame)
    if runtime.executable:
        result, trace = run_method_flow_on_frame_traced(base_frame, graph_spec, panel=panel)
        return result, trace

    conversion = graph_spec_to_pipeline_spec(graph_spec)

    error_frame = base_frame.clone()
    warnings = list(runtime.warnings or [])
    if conversion.compatible and conversion.spec is not None:
        warnings.append(
            "Advanced method flow can be exported to the linear pipeline, but automatic runtime fallback is disabled. Use explicit export/apply to linear pipeline."
        )
    error_frame.metrics = {
        "error": "Advanced method flow cannot be executed directly.",
        "issues": list(runtime.issues or []),
        "warnings": warnings,
        "runtime": "advanced_method_flow",
        "linear_export_available": bool(conversion.compatible and conversion.spec is not None),
    }
    return error_frame, []
def run_pipeline_frame(
    panel,
    roi_img: np.ndarray,
    spec: Optional[PipelineSpec] = None,
    *,
    force_save: bool = False,
    point_prompt: Optional[tuple[int, int]] = None,
) -> CVFrame:
    """Primary typed runtime entrypoint for Pipeline mode."""
    result = CVFrame.from_roi_image(roi_img)
    if point_prompt is not None:
        try:
            result.set_point_prompt(int(point_prompt[0]), int(point_prompt[1]))
        except Exception as exc:
            logger.debug("Pipeline facade: failed to set point prompt on pipeline frame", exc_info=exc)
    try:
        try:
            setattr(panel, "_pipeline_step_previews", [])
        except Exception as exc:
            logger.debug("Pipeline facade: failed to reset pipeline step previews cache", exc_info=exc)

        runtime_mode = ""
        try:
            editor = getattr(panel, "pipeline_editor", None)
            getter = getattr(editor, "get_runtime_mode_key", None)
            runtime_mode = str(getter() or "") if callable(getter) else ""
        except Exception as exc:
            logger.debug("Pipeline facade: failed to resolve pipeline runtime mode key", exc_info=exc)
            runtime_mode = ""

        if spec is None:
            method_flow_result, method_flow_trace = _run_active_method_flow_frame(panel, result)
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
                    logger.debug("Pipeline facade: failed to cache method-flow runtime artifacts on panel", exc_info=exc)
                return method_flow_result

        effective_spec = spec
        if effective_spec is None:
            try:
                editor = getattr(panel, "pipeline_editor", None)
                if editor is not None and hasattr(editor, "get_spec"):
                    effective_spec = editor.get_spec()
            except Exception as exc:
                logger.debug("Pipeline facade: failed to read linear pipeline spec from editor", exc_info=exc)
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
            return result

        logger.info(
            "Pipeline facade: runtime=%s force_save=%s path=linear_pipeline steps=%s",
            runtime_mode or "linear",
            force_save,
            len(effective_spec.steps),
        )

        if getattr(effective_spec, "auto_apply_auto_tune", False) and bool(force_save):
            stats = auto_tune_pipeline(panel, effective_spec, continue_on_error=True, show_progress=True)
            if stats.get("tuned", 0) > 0 and spec is None:
                try:
                    save_pipeline_spec(panel, effective_spec)
                except Exception as exc:
                    logger.debug("Pipeline facade: failed to save auto-tuned pipeline spec", exc_info=exc)
                try:
                    editor = getattr(panel, "pipeline_editor", None)
                    if editor is not None and hasattr(editor, "refresh_selected_step_params"):
                        editor.refresh_selected_step_params()
                except Exception as exc:
                    logger.debug("Pipeline facade: failed to refresh selected step params after auto-tune", exc_info=exc)

        result, trace = run_pipeline_on_frame_traced(result, effective_spec, panel=panel)
        try:
            setattr(panel, "_pipeline_step_previews", trace or [])
            setattr(panel, "_pipeline_frame", result)
        except Exception as exc:
            logger.debug("Pipeline facade: failed to cache linear pipeline runtime artifacts on panel", exc_info=exc)
        return result
    except Exception as exc:
        logger.exception(
            "Pipeline facade: runtime execution failed (advanced_selected=%s)",
            _get_active_method_flow_graph(panel) is not None,
        )
        result.metrics = {"error": str(exc)}
        return result
