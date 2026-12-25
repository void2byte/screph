import logging
from typing import Any, Callable, Dict

import numpy as np
from runtime.job_interruption import JobCancelled, JobDeadlineExceeded

from ..methods.core.types import (
    CVExecutionContext,
    CVExecutionMode,
    CVFrame,
    CVIssue,
    CVResultStatus,
)
from ..panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
from ..settings_access import cv_method_catalog_mode_for_panel
from screph_process.messages import translate

logger = logging.getLogger(__name__)


def _format_exception_summary(exc: Exception) -> str:
    message = str(exc or "").strip()
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def _append_metric_message(metrics_map: Dict[str, Any], key: str, message: str) -> None:
    text = str(message or "").strip()
    if not text:
        return
    existing = list(metrics_map.get(key, []) or [])
    if text not in existing:
        existing.append(text)
    metrics_map[key] = existing


def _record_suppressed_exception(
    metrics_map: Dict[str, Any],
    *,
    stage: str,
    exc: Exception,
) -> None:
    summary = f"{stage}: {_format_exception_summary(exc)}"
    _append_metric_message(metrics_map, "warnings", summary)
    details = list(metrics_map.get("suppressed_exceptions", []) or [])
    details.append(
        {
            "stage": str(stage or ""),
            "exception_type": type(exc).__name__,
            "exception_message": str(exc or ""),
        }
    )
    metrics_map["suppressed_exceptions"] = details


def _build_method_failure_frame(
    frame: CVFrame,
    *,
    mode: str,
    ui_mode: str,
    force_save: bool,
    stage: str,
    exc: Exception,
) -> CVFrame:
    result = frame.clone()
    summary = _format_exception_summary(exc)
    result.metrics.update(
        {
            "error": translate(
                "CVMessages",
                "Ошибка CV в режиме '{mode}' на этапе {stage}: {summary}",
            ).format(mode=mode, stage=stage, summary=summary),
            "exception_type": type(exc).__name__,
            "exception_message": str(exc or ""),
            "failed_stage": stage,
            "ui_mode": ui_mode,
            "force_save": bool(force_save),
        }
    )
    issue = CVIssue(
        f"{stage}: {summary}",
        status=CVResultStatus.RUNTIME_ERROR,
        code="method_execution_failed",
        source=str(mode or ""),
    )
    result.add_issue(issue)
    _append_metric_message(result.metrics, "issues", issue.message)
    return result


def run_mode_frame(panel, roi_img, *, force_save: bool = False) -> CVFrame:
    """Primary CV runtime entrypoint.

    Returns a typed ``CVFrame`` for both regular methods and Pipeline mode.
    New code should use this API instead of unpacking the legacy tuple wrapper.
    """
    mode = get_current_algo_mode_key(panel)
    from screen_selector.selector.application.camera_calibration_source import calibration_binding_for_panel
    calibration_source = calibration_binding_for_panel(panel)
    try:
        ui_mode = str(get_current_algo_ui_mode(panel) or "")
    except Exception:
        ui_mode = ""
    if mode == "Pipeline":
        pipeline_runtime = ""
        try:
            workspace = getattr(panel, "pipeline_editor", None)
            runtime_getter = getattr(workspace, "get_runtime_mode_key", None)
            pipeline_runtime = (
                str(runtime_getter() or "") if callable(runtime_getter) else ""
            )
        except Exception:
            pipeline_runtime = ""
        logger.info(
            "run_mode_frame: ui_mode=%s mode=%s pipeline_runtime=%s force_save=%s",
            ui_mode,
            mode,
            pipeline_runtime,
            force_save,
        )
        from ..pipeline.facade import run_pipeline_frame

        return run_pipeline_frame(panel, roi_img, force_save=force_save, calibration_source=calibration_source)

    logger.info(
        "run_mode_frame: ui_mode=%s mode=%s force_save=%s",
        ui_mode,
        mode,
        force_save,
    )

    from ..methods.core.registry import get_method

    frame = CVFrame.from_roi_image(roi_img)
    if calibration_source is not None:
        frame.data["calibration_source"] = calibration_source
    cv_mode = cv_method_catalog_mode_for_panel(
        panel,
        context="run_mode_frame",
    )
    method = get_method(mode, cv_mode=cv_mode) if cv_mode is not None else None
    if method is None:
        logger.warning("Unknown mode: %s for cv_mode=%s", mode, cv_mode)
        frame.metrics = {
            "error": f"Unknown mode: {mode}",
            "cv_mode": str(getattr(cv_mode, "value", cv_mode) or ""),
        }
        issue = CVIssue(
            f"Unknown mode: {mode}",
            status=CVResultStatus.USER_CONFIG_ERROR,
            code="unknown_mode",
            source=str(mode or ""),
        )
        frame.add_issue(issue)
        return frame

    params: Dict[str, Any] = {}
    suppressed_exceptions: list[tuple[str, Exception]] = []
    if hasattr(panel, "method_params_editor") and panel.method_params_editor:
        try:
            panel.method_params_editor.set_mode(mode)
            params = panel.method_params_editor.get_params()
        except Exception as exc:
            logger.exception(
                "run_mode_frame: failed to read method params mode=%s ui_mode=%s",
                mode,
                ui_mode,
            )
            suppressed_exceptions.append(("method_params_editor", exc))
            params = {}

    try:
        from ..programmable.runtime_selection import selected_cv_python

        from screen_selector.cv.reference_assets import freeze_panel_references, with_reference_pixels
        params = with_reference_pixels(params, freeze_panel_references(panel, params))
        result = method.run_node(
            frame,
            params,
            context=CVExecutionContext(
                mode=CVExecutionMode.UI,
                panel=panel,
                force_save=force_save,
                python_executable=(
                    selected_cv_python(panel=panel) if getattr(method, "step_type", "") == "python_code" else None
                ),
            ),
        )
    except Exception as exc:
        logger.exception(
            "run_mode_frame: method execution failed mode=%s ui_mode=%s force_save=%s",
            mode,
            ui_mode,
            force_save,
        )
        result = _build_method_failure_frame(
            frame,
            mode=mode,
            ui_mode=ui_mode,
            force_save=force_save,
            stage="method.run_node",
            exc=exc,
        )

    for stage, exc in suppressed_exceptions:
        _record_suppressed_exception(result.metrics, stage=stage, exc=exc)

    return result


def run_explicit_mode_frame(
    *,
    mode: str,
    ui_mode: str,
    roi_img: np.ndarray,
    params: Dict[str, Any] | None = None,
    runtime_panel: Any = None,
    force_save: bool = False,
    pipeline_spec: Any = None,
    method_flow_spec: Any = None,
    pipeline_runtime: str = "",
    input_identity: Dict[str, Any] | None = None,
    compiled_pipeline_plan: Any = None,
    compiled_graph_plan: Any = None,
    execution_mode: str = "ui",
    point_prompt: tuple[float, float] | None = None,
    cv_app_mode: str = "general",
    checkpoint: Callable[[], None] | None = None,
    python_executable: str | None = None,
    allow_custom_execution: bool | None = None,
    calibration_source: Dict[str, Any] | None = None,
) -> CVFrame:
    """Run a captured CV request without consulting live widgets."""
    normalized_mode = str(mode or "").strip()
    logger.info(
        "run_explicit_mode_frame: ui_mode=%s mode=%s pipeline_runtime=%s force_save=%s",
        str(ui_mode or ""),
        normalized_mode,
        str(pipeline_runtime or ""),
        force_save,
    )
    if normalized_mode == "Pipeline":
        from ..pipeline.facade import run_pipeline_frame

        return run_pipeline_frame(
            runtime_panel,
            np.array(roi_img, copy=True),
            spec=pipeline_spec,
            force_save=force_save,
            method_flow_spec=method_flow_spec,
            runtime_mode=str(pipeline_runtime or ""),
            input_identity=input_identity,
            compiled_plan=compiled_pipeline_plan,
            compiled_graph_plan=compiled_graph_plan,
            point_prompt=point_prompt,
            checkpoint=checkpoint,
            python_executable=python_executable,
            allow_custom_execution=allow_custom_execution,
            calibration_source=calibration_source,
        )

    from ..methods.core.registry import get_method

    frame = CVFrame.from_roi_image(
        np.array(roi_img, copy=True),
        source_identity=input_identity,
    )
    if calibration_source is not None:
        from camera_calibration.domain.binding import SourceBinding
        frame.data["calibration_source"] = SourceBinding.from_dict(calibration_source).to_dict()
    method = get_method(normalized_mode, cv_mode=cv_app_mode)
    if method is None:
        logger.error("Unknown explicit CV mode: %s", normalized_mode)
        frame.metrics = {"error": f"Unknown mode: {normalized_mode}"}
        frame.add_issue(
            CVIssue(
                f"Unknown mode: {normalized_mode}",
                status=CVResultStatus.USER_CONFIG_ERROR,
                code="unknown_mode",
                source=normalized_mode,
            )
        )
        return frame

    try:
        from ..programmable.runtime_selection import selected_cv_python

        resolved_execution_mode = CVExecutionMode(str(execution_mode or "ui"))
        if resolved_execution_mode is CVExecutionMode.POINT_PROMPT:
            if point_prompt is None:
                raise ValueError("Point-prompt execution requires one local point.")
            frame.set_point_prompt(
                float(point_prompt[0]),
                float(point_prompt[1]),
            )
        return method.run_node(
            frame,
            dict(params or {}),
            context=CVExecutionContext(
                mode=resolved_execution_mode,
                panel=runtime_panel,
                force_save=force_save,
                checkpoint=checkpoint,
                allow_custom_execution=(bool(getattr(runtime_panel, "_allow_custom_execution", False))
                                        if allow_custom_execution is None else allow_custom_execution is True),
                allow_python_code_preview=bool(getattr(runtime_panel, "_allow_python_code_preview", False)),
                python_executable=(
                    selected_cv_python(panel=runtime_panel, python_executable=python_executable)
                    if getattr(method, "step_type", "") == "python_code"
                    else python_executable if getattr(method, "step_type", "") == "depth_estimation" else None
                ),
            ),
        )
    except (InterruptedError, JobCancelled, JobDeadlineExceeded):
        raise
    except Exception as exc:
        logger.exception(
            "Explicit CV method execution failed mode=%s ui_mode=%s",
            normalized_mode,
            str(ui_mode or ""),
        )
        return _build_method_failure_frame(
            frame,
            mode=normalized_mode,
            ui_mode=str(ui_mode or ""),
            force_save=force_save,
            stage="method.run_node",
            exc=exc,
        )
