"""Read-only AutoTune preview contract for agent and CV UI callers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import logging
from typing import Any, Mapping

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutoTunePreviewRequest:
    mode: str = ""
    current_params: Mapping[str, Any] = field(default_factory=dict)
    user_goal: str = ""
    delegate_algorithm: bool = False


@dataclass(frozen=True)
class AutoTunePreviewResult:
    mode: str
    suggested_mode: str
    params: Mapping[str, Any]
    confidence: float
    explanation: str
    warnings: tuple[str, ...]
    before_params: Mapping[str, Any]
    after_params: Mapping[str, Any]
    changed_keys: tuple[str, ...]
    image_context: Mapping[str, Any]

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["warnings"] = list(self.warnings)
        payload["changed_keys"] = list(self.changed_keys)
        return payload


def preview_auto_tune(
    panel: object, request: AutoTunePreviewRequest
) -> AutoTunePreviewResult:
    """Return an AutoTune suggestion without applying it to the CV panel."""
    if panel is None:
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_panel_missing",
            "CV panel is required for AutoTune preview.",
        )

    mode = _resolve_mode(panel, request.mode)
    before_params = _resolve_current_params(panel, request.current_params)
    analysis_image, request_image, context_image = _prepare_tuning_images(panel)
    if analysis_image is None:
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_no_image",
            "AutoTune preview requires selected ROI or full-image input.",
        )

    tuner = _get_auto_tuner(panel)
    if tuner is None:
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_runtime_unavailable",
            "AutoTune runtime is unavailable.",
        )
    from vision.auto_tune.config import TuningMode

    if getattr(getattr(tuner, "config", None), "mode", None) == TuningMode.LLM_ONLY:
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_async_required",
            "VLM image processing requires cv.describe_auto_tune and a confirmed cv.start_auto_tune job.",
        )
    return execute_auto_tune(
        tuner,
        AutoTunePreviewRequest(
            mode, before_params, request.user_goal, request.delegate_algorithm
        ),
        analysis_image=analysis_image,
        request_image=request_image,
        context_image=context_image,
    )


def invoke_auto_tuner(
    tuner,
    *,
    delegate_algorithm=False,
    image,
    mode="",
    current_params=None,
    request_image=None,
    user_goal=None,
    progress_callback=None,
    cancel_requested=None,
):
    """Shared provider entry for ROI buttons, method settings and agent jobs."""
    callbacks = {}
    if progress_callback is not None:
        callbacks["progress_callback"] = progress_callback
    if cancel_requested is not None:
        callbacks["cancel_requested"] = cancel_requested
    if delegate_algorithm:
        return tuner.suggest_algorithm_with_params(
            image, user_goal=user_goal, request_image=request_image, **callbacks
        )
    if current_params is not None:
        callbacks["current_params"] = dict(current_params)
    return tuner.suggest_params(
        image,
        mode,
        user_goal=user_goal,
        request_image=request_image,
        **callbacks,
    )


def execute_auto_tune(
    tuner,
    request,
    *,
    analysis_image,
    request_image,
    context_image=None,
    progress_callback=None,
    cancel_requested=None,
):
    """Worker entry: immutable inputs only; no widget access or implicit apply."""
    mode, before_params = request.mode, dict(request.current_params)
    if bool(request.delegate_algorithm):
        return _preview_delegated_algorithm(
            tuner,
            analysis_image=analysis_image,
            request_image=request_image,
            context_image=context_image,
            before_mode=mode,
            before_params=before_params,
            user_goal=request.user_goal,
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )
    supported = getattr(tuner, "is_supported", None)
    if callable(supported) and not bool(supported(mode)):
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_unsupported_method",
            f"AutoTune does not support method: {mode}.",
            details={"mode": mode},
        )

    try:
        result = invoke_auto_tuner(
            tuner,
            image=analysis_image,
            mode=mode,
            current_params=dict(before_params),
            request_image=request_image,
            user_goal=str(request.user_goal or "") or None,
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )
    except AutoTunePreviewError:
        raise
    except Exception as exc:
        logger.exception("agent.cv.auto_tune_preview_failed")
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_failed",
            str(exc) or "AutoTune preview failed.",
            details={"mode": mode},
        ) from exc

    suggested_params = _mapping_from_attr(result, "params")
    after_params = dict(before_params)
    after_params.update(suggested_params)
    changed_keys = tuple(
        sorted(
            key
            for key in after_params
            if before_params.get(key) != after_params.get(key)
        )
    )
    return AutoTunePreviewResult(
        mode=mode,
        suggested_mode=mode,
        params=suggested_params,
        confidence=_safe_float(getattr(result, "confidence", 0.0)),
        explanation=str(getattr(result, "explanation", "") or ""),
        warnings=tuple(
            str(item) for item in list(getattr(result, "warnings", []) or [])
        ),
        before_params=before_params,
        after_params=after_params,
        changed_keys=changed_keys,
        image_context={
            "analysis_image_available": analysis_image is not None,
            "request_image_available": request_image is not None,
            "context_image_available": context_image is not None,
            "analysis_shape": _shape_summary(analysis_image),
            "request_shape": _shape_summary(request_image),
            "context_shape": _shape_summary(context_image),
        },
    )


def _preview_delegated_algorithm(
    tuner: object,
    *,
    analysis_image: object,
    request_image: object,
    context_image: object,
    before_mode: str,
    before_params: Mapping[str, Any],
    user_goal: str,
    progress_callback=None,
    cancel_requested=None,
) -> AutoTunePreviewResult:
    delegate = getattr(tuner, "suggest_algorithm_with_params", None)
    if not callable(delegate):
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_delegate_api_unavailable",
            "AutoTune runtime does not expose delegate algorithm preview.",
        )
    try:
        algorithm_result, params_result = invoke_auto_tuner(
            tuner,
            delegate_algorithm=True,
            image=analysis_image,
            user_goal=str(user_goal or "") or None,
            request_image=request_image,
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )
    except AutoTunePreviewError:
        raise
    except Exception as exc:
        logger.exception("agent.cv.auto_tune_delegate_preview_failed")
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_delegate_failed",
            str(exc) or "AutoTune delegate preview failed.",
            details={"mode": before_mode},
        ) from exc

    suggested_mode = str(getattr(algorithm_result, "algorithm", "") or "").strip()
    if not suggested_mode:
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_delegate_result_invalid",
            "AutoTune delegate result does not contain algorithm.",
            details={"mode": before_mode},
        )
    suggested_params = _mapping_from_attr(params_result, "params")
    if suggested_mode == before_mode:
        after_params = dict(before_params)
        after_params.update(suggested_params)
        comparison_before = before_params
    else:
        after_params = dict(suggested_params)
        comparison_before = {}
    changed_keys = tuple(
        sorted(
            key
            for key in after_params
            if comparison_before.get(key) != after_params.get(key)
        )
    )
    warnings = list(getattr(algorithm_result, "warnings", []) or [])
    warnings.extend(
        str(item) for item in list(getattr(params_result, "warnings", []) or [])
    )
    return AutoTunePreviewResult(
        mode=before_mode,
        suggested_mode=suggested_mode,
        params=suggested_params,
        confidence=_safe_float(getattr(algorithm_result, "confidence", 0.0)),
        explanation=str(getattr(algorithm_result, "reasoning", "") or ""),
        warnings=tuple(str(item) for item in warnings),
        before_params=before_params,
        after_params=after_params,
        changed_keys=changed_keys,
        image_context={
            "analysis_image_available": analysis_image is not None,
            "request_image_available": request_image is not None,
            "context_image_available": context_image is not None,
            "analysis_shape": _shape_summary(analysis_image),
            "request_shape": _shape_summary(request_image),
            "context_shape": _shape_summary(context_image),
            "delegate_algorithm": True,
            "alternatives": list(getattr(algorithm_result, "alternatives", []) or []),
        },
    )


class AutoTunePreviewError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code or "agent.cv.auto_tune_failed")
        self.details = dict(details or {})


def _resolve_mode(panel: object, requested_mode: str) -> str:
    mode = str(requested_mode or "").strip()
    if mode:
        return mode
    try:
        from screen_selector.cv.panel.constants import get_current_algo_mode_key

        mode = str(get_current_algo_mode_key(panel) or "").strip()
    except Exception as exc:
        logger.exception("agent.cv.auto_tune_mode_read_failed")
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_mode_unavailable",
            str(exc) or "CV mode is unavailable.",
        ) from exc
    if not mode:
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_mode_unavailable",
            "CV mode is unavailable.",
        )
    return mode


def _resolve_current_params(
    panel: object,
    requested_params: Mapping[str, Any],
) -> dict[str, Any]:
    if isinstance(requested_params, Mapping) and requested_params:
        return dict(requested_params)
    editor = getattr(panel, "method_params_editor", None)
    getter = getattr(editor, "get_params", None)
    if not callable(getter):
        return {}
    params = getter()
    if not isinstance(params, Mapping):
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_params_unavailable",
            "Current CV params are not a mapping.",
        )
    return dict(params)


def _prepare_tuning_images(panel: object) -> tuple[object, object, object]:
    try:
        from screen_selector.cv.auto_tune.ui import prepare_tuning_images

        return prepare_tuning_images(panel)
    except AutoTunePreviewError:
        raise
    except Exception as exc:
        logger.exception("agent.cv.auto_tune_image_prepare_failed")
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_image_prepare_failed",
            str(exc) or "Failed to prepare AutoTune images.",
        ) from exc


def _get_auto_tuner(panel: object) -> object:
    try:
        from screen_selector.cv.auto_tune.ui import get_auto_tuner

        return get_auto_tuner(panel)
    except Exception as exc:
        logger.exception("agent.cv.auto_tune_runtime_failed")
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_runtime_failed",
            str(exc) or "Failed to load AutoTune runtime.",
        ) from exc


def _mapping_from_attr(value: object, attr: str) -> dict[str, Any]:
    raw = getattr(value, attr, None)
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise AutoTunePreviewError(
            "agent.cv.auto_tune_result_invalid",
            f"AutoTune result {attr} must be a mapping.",
        )
    return dict(raw)


def _safe_float(value: object) -> float:
    try:
        return float(value)
    except Exception:
        return 0.0


def _shape_summary(image: object) -> list[int]:
    shape = getattr(image, "shape", None)
    if not shape:
        return []
    try:
        return [int(item) for item in tuple(shape)[:3]]
    except Exception:
        return []
