from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from PySide6.QtCore import QCoreApplication
from vision.auto_tune.config import TuningMode, get_config

from ..auto_tune.method_settings import (
    MethodAutoTuneSuggestion,
    resolve_auto_tune_mode_for_step_type,
    suggest_method_params,
)
from ..methods.core.param_normalization import normalize_external_cv_params
from ..utils import get_logger
from ..app_mode import AppMode
from .models import StepSpec
from .registry import normalize_step_params

logger = get_logger(__name__)


def _settings_manager_for_panel(panel):
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def _set_metrics_label(panel, text: str, *, context: str) -> None:
    try:
        panel.metrics_label.setText(text)
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to update metrics label (%s)", context, exc_info=exc)


def _step_type_to_mode(
    step_type: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Optional[str]:
    """Resolve pipeline step type to the registered method mode name."""
    return resolve_auto_tune_mode_for_step_type(step_type, cv_mode=cv_mode) or None


def _apply_tuned_params_to_step(
    step: StepSpec,
    mode: str,
    params: Dict[str, Any],
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> None:
    merged = normalize_step_params(step.type, dict(step.params or {}), cv_mode=cv_mode)
    merged.update(normalize_external_cv_params(mode, params, cv_mode=cv_mode))
    step.params = normalize_step_params(step.type, merged, cv_mode=cv_mode)


def get_step_auto_button_text(panel) -> str:
    try:
        config = get_config(_settings_manager_for_panel(panel))
        if config.mode is TuningMode.HEURISTIC:
            return QCoreApplication.translate('PipelineAutoTune', "Auto")
        return QCoreApplication.translate('PipelineAutoTune', "VLM")
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to resolve step auto button text", exc_info=exc)
        return QCoreApplication.translate('PipelineAutoTune', "VLM")


def auto_tune_step(
    panel,
    step: StepSpec,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
    user_goal: Optional[str] = None,
    owner=None,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    from .authoring_scope import active_authoring_scope
    if active_authoring_scope(panel) is not None:
        return False, {"error": "scoped_manual_parameters", "message": "Tune scoped parameters manually on the selected input."}
    step_type = str(step.type or "").strip()
    mode = _step_type_to_mode(step_type, cv_mode=cv_mode)
    if not mode:
        return False, {"error": "unsupported_step"}

    ok, payload = suggest_method_params(
        panel,
        mode,
        current_params=dict(step.params or {}),
        user_goal=user_goal,
        owner=owner or panel,
        status_callback=lambda text: _set_metrics_label(
            panel,
            text,
            context="method_settings_tune",
        ),
    )
    if not ok:
        if isinstance(payload, dict) and payload.get("error") == "unsupported_method":
            return False, {"error": "unsupported_step"}
        return False, payload if isinstance(payload, dict) else {"error": "tune_failed"}

    if not isinstance(payload, MethodAutoTuneSuggestion):
        return False, {"error": "tune_failed"}

    tuned_params = dict(payload.params or {})
    _apply_tuned_params_to_step(step, mode, tuned_params, cv_mode=cv_mode)

    try:
        conf_pct = int(float(payload.confidence) * 100)
        expl = str(payload.explanation or "")
        _set_metrics_label(
            panel,
            QCoreApplication.translate('PipelineAutoTune', "Auto ({}%): {}").format(conf_pct, expl),
            context="success",
        )
    except Exception as exc:
        logger.debug("Pipeline auto-tune: failed to format tuned result summary", exc_info=exc)

    return True, tuned_params
