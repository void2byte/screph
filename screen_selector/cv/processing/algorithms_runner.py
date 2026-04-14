import logging
from typing import Any, Dict

import numpy as np

from ..methods.core.types import CVExecutionContext, CVExecutionMode, CVFrame
from ..panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode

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
            "error": f"Ошибка CV в режиме '{mode}' на этапе {stage}: {summary}",
            "exception_type": type(exc).__name__,
            "exception_message": str(exc or ""),
            "failed_stage": stage,
            "ui_mode": ui_mode,
            "force_save": bool(force_save),
        }
    )
    _append_metric_message(result.metrics, "issues", f"{stage}: {summary}")
    return result


def run_mode_frame(panel, roi_img, *, force_save: bool = False) -> CVFrame:
    """Primary CV runtime entrypoint.

    Returns a typed ``CVFrame`` for both regular methods and Pipeline mode.
    New code should use this API instead of unpacking the legacy tuple wrapper.
    """
    mode = get_current_algo_mode_key(panel)
    try:
        ui_mode = str(get_current_algo_ui_mode(panel) or "")
    except Exception:
        ui_mode = ""
    if mode == "Pipeline":
        pipeline_runtime = ""
        try:
            workspace = getattr(panel, "pipeline_editor", None)
            runtime_getter = getattr(workspace, "get_runtime_mode_key", None)
            pipeline_runtime = str(runtime_getter() or "") if callable(runtime_getter) else ""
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

        return run_pipeline_frame(panel, roi_img, force_save=force_save)

    logger.info(
        "run_mode_frame: ui_mode=%s mode=%s force_save=%s",
        ui_mode,
        mode,
        force_save,
    )

    from ..methods.core.registry import get_method

    frame = CVFrame.from_roi_image(roi_img)
    method = get_method(mode)
    if method is None:
        logger.warning("Unknown mode: %s", mode)
        frame.metrics = {"error": f"Unknown mode: {mode}"}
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
        result = method.run_node(
            frame,
            params,
            context=CVExecutionContext(
                mode=CVExecutionMode.UI,
                panel=panel,
                force_save=force_save,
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
