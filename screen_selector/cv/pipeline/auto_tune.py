from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from vision.auto_tune.config import TuningMode, get_config

from ..auto_tune.llm_dialog import (
    LLMProgressDialog,
    show_llm_error_dialog,
    show_llm_warning_dialog,
)
from ..auto_tune.ui import get_auto_tuner, prepare_tuning_images
from ..utils import get_logger
from .models import PipelineSpec, StepSpec

logger = get_logger(__name__)


def _set_metrics_label(panel, text: str, *, context: str) -> None:
    try:
        panel.metrics_label.setText(text)
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to update metrics label (%s)", context, exc_info=exc)


def _get_image_for_tuning(panel):
    try:
        image, request_image, _context_image = prepare_tuning_images(panel)
        return image, request_image
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to prepare tuning images", exc_info=exc)
        return None, None


def _step_type_to_mode(step_type: str) -> Optional[str]:
    """Resolve pipeline step type to the registered method mode name."""
    try:
        from ..methods.core.registry import get_method_by_step_type

        method = get_method_by_step_type(step_type)
        if method is not None:
            return str(getattr(method, "name", "") or "").strip() or None
    except Exception as exc:
        logger.debug(
            "Pipeline auto-tune: failed to resolve step type to CV mode step_type=%s",
            step_type,
            exc_info=exc,
        )
    return None


def _apply_tuned_params_to_step(step: StepSpec, mode: str, params: Dict[str, Any]) -> None:
    p = dict(step.params or {})

    if mode in ("Edges", "Contours"):
        if "threshold1" in params:
            p["threshold1"] = int(params["threshold1"])
        if "threshold2" in params:
            p["threshold2"] = int(params["threshold2"])
        if "blur" in params:
            p["blur"] = int(params["blur"])
        if "aperture_size" in params:
            p["aperture_size"] = int(params["aperture_size"])
        if "l2gradient" in params:
            p["l2gradient"] = bool(params["l2gradient"])

    if mode == "Color":
        for key in ("h_min", "h_max", "s_min", "s_max", "v_min", "v_max"):
            if key in params:
                p[key] = int(params[key])

    if mode == "Color-KMeans":
        if "kmeans_k" in params:
            p["k"] = int(params["kmeans_k"])
        elif "k" in params:
            p["k"] = int(params["k"])
        if "space" in params:
            p["space"] = str(params["space"] or "HSV").strip().upper()
        if "pick" in params:
            p["pick"] = str(params["pick"] or "center").strip().lower()

    if mode == "Seg-GrabCut":
        if "gc_iters" in params:
            p["iterations"] = int(params["gc_iters"])
        elif "iterations" in params:
            p["iterations"] = int(params["iterations"])
        if "rect_margin_pct" in params:
            p["rect_margin_pct"] = float(params["rect_margin_pct"])

    if mode == "Seg-Watershed":
        for key in ("blur_k", "opening_iterations", "background_iterations"):
            if key in params:
                p[key] = int(params[key])
        if "foreground_ratio" in params:
            p["foreground_ratio"] = float(params["foreground_ratio"])
        if "invert" in params:
            p["invert"] = bool(params["invert"])

    if mode == "Hough-Lines":
        if "hough_min_len" in params:
            p["min_line_length"] = int(params["hough_min_len"])
        elif "min_line_length" in params:
            p["min_line_length"] = int(params["min_line_length"])
        if "hough_max_gap" in params:
            p["max_line_gap"] = int(params["hough_max_gap"])
        elif "max_line_gap" in params:
            p["max_line_gap"] = int(params["max_line_gap"])

    if mode == "Hough-Circles":
        if "hough_dp" in params:
            p["dp"] = float(params["hough_dp"])
        elif "dp" in params:
            p["dp"] = float(params["dp"])
        if "hough_min_dist" in params:
            p["min_dist"] = int(params["hough_min_dist"])
        elif "min_dist" in params:
            p["min_dist"] = int(params["min_dist"])
        for key in ("param1", "param2", "min_radius", "max_radius"):
            if key in params:
                p[key] = int(params[key])

    if mode == "Connected-Components":
        if "thresh_method" in params:
            p["thresh_method"] = str(params["thresh_method"] or "otsu").strip().lower()
        if "cc_area_min" in params:
            p["area_min"] = int(params["cc_area_min"])
        elif "area_min" in params:
            p["area_min"] = int(params["area_min"])
        if "cc_area_max" in params:
            p["area_max"] = int(params["cc_area_max"])
        elif "area_max" in params:
            p["area_max"] = int(params["area_max"])

    if mode == "Contours":
        if "contour_area_min" in params:
            p["contour_area_min"] = float(params["contour_area_min"])
        elif "area_min" in params:
            p["contour_area_min"] = float(params["area_min"])
        if "contour_area_max" in params:
            p["contour_area_max"] = float(params["contour_area_max"])
        elif "area_max" in params:
            p["contour_area_max"] = float(params["area_max"])
        if "contour_circ_min" in params:
            p["contour_circ_min"] = float(params["contour_circ_min"])
        elif "circularity_min" in params:
            p["contour_circ_min"] = float(params["circularity_min"])

    if mode == "MSER":
        if "mser_delta" in params:
            p["delta"] = int(params["mser_delta"])
        elif "delta" in params:
            p["delta"] = int(params["delta"])
        if "mser_min_area" in params:
            p["min_area"] = int(params["mser_min_area"])
        elif "min_area" in params:
            p["min_area"] = int(params["min_area"])
        if "mser_max_area" in params:
            p["max_area"] = int(params["mser_max_area"])
        elif "max_area" in params:
            p["max_area"] = int(params["max_area"])
        if "max_variation" in params:
            p["max_variation"] = float(params["max_variation"])

    try:
        from .registry import normalize_step_params

        step.params = normalize_step_params(step.type, p)
    except Exception as exc:
        logger.debug(
            "Pipeline auto-tune: failed to normalize tuned params for step_type=%s; using raw params",
            str(getattr(step, "type", "") or ""),
            exc_info=exc,
        )
        step.params = p


def get_step_auto_button_text(panel) -> str:
    try:
        config = get_config()
        labels = {
            TuningMode.HEURISTIC: panel.tr("Auto"),
            TuningMode.LLM_ASSISTED: panel.tr("Auto+AI"),
            TuningMode.LLM_ONLY: panel.tr("AI"),
        }
        return labels.get(config.mode, panel.tr("Auto"))
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to resolve step auto button text", exc_info=exc)
        return panel.tr("Auto")


def auto_tune_step(panel, step: StepSpec) -> Tuple[bool, Optional[Dict[str, Any]]]:
    step_type = str(step.type or "").strip()
    mode = _step_type_to_mode(step_type)
    if not mode:
        return False, {"error": "unsupported_step"}

    tuner = get_auto_tuner(panel)
    if tuner is None:
        return False, {"error": "tuner_unavailable"}

    image, request_image = _get_image_for_tuning(panel)
    if image is None or getattr(image, "size", 0) == 0:
        _set_metrics_label(
            panel,
            panel.tr("Select an ROI or enable 'Full image'"),
            context="no_image",
        )
        return False, {"error": "no_image"}

    config = get_config()
    uses_llm_for_params = config.mode in (
        TuningMode.LLM_ASSISTED,
        TuningMode.LLM_ONLY,
    )

    result = None
    if uses_llm_for_params:
        dialog = LLMProgressDialog(
            panel,
            title=panel.tr("Tune Parameters"),
            message=panel.tr(f"Tuning parameters for {mode}..."),
        )

        def suggest_params_task():
            return tuner.suggest_params(
                image,
                mode,
                request_image=request_image,
            )

        success, params_result = dialog.run_task(suggest_params_task)
        if not success:
            if dialog.was_cancelled:
                _set_metrics_label(panel, panel.tr("Parameter tuning cancelled"), context="cancelled")
            else:
                show_llm_error_dialog(
                    panel,
                    str(params_result),
                    panel.tr("LLM error while tuning parameters"),
                )
                _set_metrics_label(
                    panel,
                    panel.tr(f"Tuning error: {params_result}"),
                    context="llm_failed",
                )
            return False, {"error": "llm_failed", "details": str(params_result)}
        result = params_result
        if getattr(result, "warnings", None):
            try:
                detailed = "\n".join(result.warnings)
            except Exception as exc:
                logger.debug("Pipeline auto-tune: failed to join LLM warnings", exc_info=exc)
                detailed = ""
            if detailed:
                show_llm_warning_dialog(panel, detailed, panel.tr("LLM warning"))
    else:
        try:
            result = tuner.suggest_params(
                image,
                mode,
                request_image=request_image,
            )
        except Exception as e:
            logger.debug("Pipeline auto-tune: heuristic/local tuning failed mode=%s", mode, exc_info=e)
            _set_metrics_label(panel, panel.tr(f"Error: {e}"), context="tune_failed")
            return False, {"error": "tune_failed", "details": str(e)}

    if result is None or getattr(result, "confidence", 0.0) < 0.1:
        expl = str(getattr(result, "explanation", "") or "") if result else ""
        _set_metrics_label(
            panel,
            panel.tr(f"{expl or 'Could not tune parameters'}"),
            context="low_confidence",
        )
        return False, {"error": "low_confidence"}

    tuned_params = dict(getattr(result, "params", {}) or {})
    _apply_tuned_params_to_step(step, mode, tuned_params)

    try:
        conf_pct = int(float(getattr(result, "confidence", 0.0)) * 100)
        expl = str(getattr(result, "explanation", "") or "")
        _set_metrics_label(
            panel,
            panel.tr(f"Auto ({conf_pct}%): {expl}"),
            context="success",
        )
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to format tuned result summary", exc_info=exc)

    return True, tuned_params


def auto_tune_pipeline(
    panel,
    spec: PipelineSpec,
    *,
    continue_on_error: bool = True,
    show_progress: bool = True,
) -> Dict[str, int]:
    steps = [s for s in (spec.steps or []) if isinstance(s, StepSpec) and s.enabled]
    if not steps:
        return {"tuned": 0, "skipped_unsupported": 0, "failed": 0, "cancelled": 0}

    progress = None
    if show_progress and len(steps) > 1:
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QApplication, QProgressDialog

            progress = QProgressDialog(
                panel.tr("Auto-tuning pipeline..."),
                panel.tr("Cancel"),
                0,
                len(steps),
                panel,
            )
            progress.setWindowModality(Qt.WindowModality.WindowModal)
            progress.setMinimumDuration(0)
            progress.setValue(0)
        except Exception as exc:
            logger.debug("Pipeline auto-tune: failed to create progress dialog", exc_info=exc)
            progress = None

    tuned = 0
    skipped_unsupported = 0
    failed = 0
    cancelled = 0

    for i, step in enumerate(steps, start=1):
        if progress is not None:
            try:
                if progress.wasCanceled():
                    cancelled = 1
                    break
                progress.setValue(i - 1)
                try:
                    QApplication.processEvents()
                except Exception as exc:
                    logger.debug("Pipeline auto-tune: failed to process Qt events during progress update", exc_info=exc)
            except Exception as exc:
                logger.debug("Pipeline auto-tune: failed to update progress dialog", exc_info=exc)

        ok, info = auto_tune_step(panel, step)
        if ok:
            tuned += 1
            continue

        if isinstance(info, dict) and info.get("error") == "unsupported_step":
            skipped_unsupported += 1
            continue

        failed += 1
        if not continue_on_error:
            break

    if progress is not None:
        try:
            progress.setValue(len(steps))
        except Exception as exc:
            logger.debug("Pipeline auto-tune: failed to finalize progress dialog", exc_info=exc)

    return {
        "tuned": tuned,
        "skipped_unsupported": skipped_unsupported,
        "failed": failed,
        "cancelled": cancelled,
    }
