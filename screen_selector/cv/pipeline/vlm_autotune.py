from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any, Callable, Dict, List, Mapping, Optional

import numpy as np

from ..auto_tune.ui import get_auto_tuner, prepare_tuning_images
from ..app_mode import AppMode, parse_app_mode
from ..methods.core.param_normalization import (
    _SKIP,
    clamp_param_value,
    coerce_param_value,
)
from ..methods.core.types import CVFrame
from ..utils import get_logger
from .compatibility import analyze_pipeline_spec
from .engine import run_pipeline_on_frame_traced
from .models import PipelineSpec, StepSpec, new_step, serialize_pipeline_spec
from .persistence import load_pipeline_spec
from .registry import (
    get_step_definitions_from_registry,
    get_step_descriptors_from_registry,
    normalize_step_params,
    remap_step_param_aliases,
)
from screph_process.messages import translate

logger = get_logger(__name__)

PIPELINE_DRAFT_VALIDATOR_VERSION = "cv_pipeline_vlm_draft_validator_v1"


@dataclass
class PipelineDraftStepReport:
    index: int
    requested_type: str
    accepted: bool = False
    step_id: str = ""
    step_type: str = ""
    title: str = ""
    enabled: bool = True
    params: Dict[str, Any] = field(default_factory=dict)
    explanation: str = ""
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


@dataclass
class PipelineDraft:
    spec: PipelineSpec
    confidence: float = 0.0
    goal_summary: str = ""
    explanation: str = ""
    step_reports: List[PipelineDraftStepReport] = field(default_factory=list)
    validation_errors: List[str] = field(default_factory=list)
    validation_warnings: List[str] = field(default_factory=list)
    model_warnings: List[str] = field(default_factory=list)
    alternatives: List[Dict[str, Any]] = field(default_factory=list)
    raw_response: Dict[str, Any] = field(default_factory=dict)
    catalog_hash: str = ""
    before_spec_hash: str = ""
    draft_spec_hash: str = ""
    image_hash: str = ""
    ui_mode_key: str = ""
    algo_mode_key: str = ""
    validator_version: str = PIPELINE_DRAFT_VALIDATOR_VERSION
    raw_response_hash: str = ""

    @property
    def can_apply(self) -> bool:
        return bool(self.spec.steps) and not self.validation_errors


@dataclass
class PipelineDraftDryRunResult:
    ok: bool = False
    warnings: List[str] = field(default_factory=list)
    error: str = ""
    steps_run: int = 0
    trace_summary: List[Dict[str, Any]] = field(default_factory=list)
    metrics_summary: Dict[str, Any] = field(default_factory=dict)


def build_pipeline_catalog(
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> Dict[str, Any]:
    resolved_mode = parse_app_mode(cv_mode)
    definitions = get_step_definitions_from_registry(cv_mode=resolved_mode)
    descriptors = get_step_descriptors_from_registry(cv_mode=resolved_mode)
    catalog: Dict[str, Any] = {}
    for step_type, definition in sorted(definitions.items()):
        descriptor = descriptors.get(step_type)
        catalog[step_type] = {
            "step_type": step_type,
            "title": str(getattr(definition, "title", "") or step_type),
            "family": _descriptor_family(descriptor),
            "inputs": _port_list(getattr(descriptor, "inputs", ()) if descriptor is not None else ()),
            "outputs": _port_list(getattr(descriptor, "outputs", ()) if descriptor is not None else ()),
            "terminal_in_pipeline": bool(
                getattr(descriptor, "terminal_in_pipeline", False)
                if descriptor is not None
                else False
            ),
            "changes_geometry": bool(
                getattr(definition, "changes_geometry", False)
                or (
                    getattr(descriptor, "changes_geometry", False)
                    if descriptor is not None
                    else False
                )
            ),
            "default_params": dict(getattr(definition, "default_params", {}) or {}),
            "params": [_param_to_catalog_item(param) for param in tuple(getattr(definition, "params", ()) or ())],
        }
    return catalog


def build_pipeline_draft_from_suggestion(
    suggestion,
    *,
    before_spec: Optional[PipelineSpec] = None,
    image: Optional[np.ndarray] = None,
    catalog: Optional[Mapping[str, Any]] = None,
    mode_snapshot: Optional[Mapping[str, Any]] = None,
) -> PipelineDraft:
    before = before_spec or PipelineSpec()
    cv_mode = parse_app_mode(getattr(before, "cv_mode", AppMode.GENERAL))
    active_catalog = dict(catalog or build_pipeline_catalog(cv_mode=cv_mode))
    mode_data = dict(mode_snapshot or {})
    step_reports: List[PipelineDraftStepReport] = []
    steps: List[StepSpec] = []
    validation_errors: List[str] = []
    validation_warnings: List[str] = []
    definitions = get_step_definitions_from_registry(cv_mode=cv_mode)

    raw_steps = list(getattr(suggestion, "steps", []) or [])
    if len(raw_steps) > 8:
        validation_errors.append(translate(
            "CVMessages",
            "VLM вернула больше 8 шагов; черновик отклонён.",
        ))
        raw_steps = raw_steps[:8]

    for index, raw_step in enumerate(raw_steps, start=1):
        requested_type = str(getattr(raw_step, "type", "") or "").strip()
        report = PipelineDraftStepReport(
            index=index,
            requested_type=requested_type,
            enabled=bool(getattr(raw_step, "enabled", True)),
            explanation=str(getattr(raw_step, "explanation", "") or ""),
        )
        step_reports.append(report)

        definition = definitions.get(requested_type)
        if definition is None:
            report.errors.append(translate(
                "CVMessages",
                "Неизвестный step_type: {requested_type}",
            ).format(requested_type=requested_type or '<empty>'))
            validation_errors.extend(report.errors)
            continue

        params, warnings, errors = validate_params_for_step(
            requested_type,
            dict(getattr(raw_step, "params", {}) or {}),
            cv_mode=cv_mode,
        )
        report.warnings.extend(warnings)
        report.errors.extend(errors)
        if errors:
            validation_errors.extend(
                f"{requested_type}: {message}" for message in errors
            )

        step = new_step(requested_type, params)
        step.enabled = report.enabled
        report.accepted = True
        report.step_id = str(step.id)
        report.step_type = requested_type
        report.title = str(getattr(definition, "title", "") or requested_type)
        report.params = dict(step.params or {})
        steps.append(step)

    spec = PipelineSpec(
        version=2,
        cv_mode=cv_mode,
        steps=steps,
    )

    if not steps:
        validation_errors.append(translate(
            "CVMessages",
            "VLM не предложила ни одного применимого шага.",
        ))
    elif not any(bool(getattr(step, "enabled", True)) for step in steps):
        validation_errors.append(translate("CVMessages", "Все предложенные шаги отключены."))

    compatibility = analyze_pipeline_spec(spec)
    for step in steps:
        report = compatibility.get(str(step.id))
        if report is None:
            continue
        for issue in list(getattr(report, "issues", []) or []):
            validation_errors.append(f"{step.type}: {issue}")
        for warning in list(getattr(report, "warnings", []) or []):
            validation_warnings.append(f"{step.type}: {warning}")
        for adapter in list(getattr(report, "adapters", []) or []):
            validation_warnings.append(f"{step.type}: {adapter}")

    raw_response = dict(getattr(suggestion, "raw_response", {}) or {})
    return PipelineDraft(
        spec=spec,
        confidence=_safe_confidence(getattr(suggestion, "confidence", 0.0)),
        goal_summary=str(getattr(suggestion, "goal_summary", "") or ""),
        explanation=str(getattr(suggestion, "explanation", "") or ""),
        step_reports=step_reports,
        validation_errors=_dedupe(validation_errors),
        validation_warnings=_dedupe(validation_warnings),
        model_warnings=list(getattr(suggestion, "warnings", []) or []),
        alternatives=list(getattr(suggestion, "alternatives", []) or []),
        raw_response=raw_response,
        catalog_hash=catalog_hash(active_catalog),
        before_spec_hash=pipeline_spec_hash(before),
        draft_spec_hash=pipeline_spec_hash(spec),
        image_hash=image_hash(image),
        ui_mode_key=str(mode_data.get("ui_mode", "") or ""),
        algo_mode_key=str(mode_data.get("algo_mode", "") or ""),
        validator_version=PIPELINE_DRAFT_VALIDATOR_VERSION,
        raw_response_hash=_json_hash(raw_response) if raw_response else "",
    )


def validate_params_for_step(
    step_type: str,
    params: Mapping[str, Any] | None,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> tuple[Dict[str, Any], List[str], List[str]]:
    resolved_mode = parse_app_mode(cv_mode)
    definitions = get_step_definitions_from_registry(cv_mode=resolved_mode)
    definition = definitions.get(str(step_type or "").strip())
    if definition is None:
        return {}, [], [translate(
            "CVMessages",
            "Неизвестный step_type: {step_type}",
        ).format(step_type=step_type)]

    remapped = remap_step_param_aliases(step_type, dict(params or {}))
    schema = tuple(getattr(definition, "params", ()) or ())
    schema_by_name = {
        str(getattr(param, "name", "") or "").strip(): param
        for param in schema
        if str(getattr(param, "name", "") or "").strip()
    }
    warnings: List[str] = []
    errors: List[str] = []
    normalized_overrides: Dict[str, Any] = {}

    for raw_key, value in remapped.items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        param = schema_by_name.get(key)
        if param is None:
            warnings.append(translate(
                "CVMessages",
                "Параметр '{key}' не входит в схему и будет отброшен.",
            ).format(key=key))
            continue
        coerced = coerce_param_value(param, value)
        if coerced is _SKIP:
            errors.append(translate(
                "CVMessages",
                "Параметр '{key}' имеет неподдерживаемое значение: {value!r}.",
            ).format(key=key, value=value))
            continue
        try:
            clamped = clamp_param_value(param, coerced)
        except Exception:
            errors.append(translate(
                "CVMessages",
                "Параметр '{key}' не удалось привести к допустимому диапазону.",
            ).format(key=key))
            continue
        if isinstance(clamped, float) and not math.isfinite(clamped):
            errors.append(translate(
                "CVMessages",
                "Параметр '{key}' должен быть конечным числом.",
            ).format(key=key))
            continue
        if clamped != coerced:
            warnings.append(translate(
                "CVMessages",
                "Параметр '{key}' скорректирован: {coerced!r} -> {clamped!r}.",
            ).format(key=key, coerced=coerced, clamped=clamped))
        normalized_overrides[key] = clamped

    return (
        normalize_step_params(
            step_type,
            normalized_overrides,
            cv_mode=resolved_mode,
        ),
        warnings,
        errors,
    )


def suggest_pipeline_draft(
    panel,
    *,
    user_goal: Optional[str] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
    cancel_requested: Optional[Callable[[], bool]] = None,
) -> PipelineDraft:
    _raise_if_cancelled(cancel_requested)
    _emit_progress(progress_callback, translate(
        "CVMessages",
        "Готовим изображение для VLM-построения цепочки.",
    ))
    image, request_image, _context_image = prepare_tuning_images(panel)
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise ValueError(translate("CVMessages", "Нет изображения для VLM-построения цепочки"))

    _emit_progress(progress_callback, translate(
        "CVMessages",
        "Получаем автоподбор и каталог операций.",
    ))
    tuner = get_auto_tuner(panel)
    if tuner is None:
        raise RuntimeError(translate("CVMessages", "AutoTuner недоступен"))

    before_spec = _current_pipeline_spec(panel)
    catalog = build_pipeline_catalog(cv_mode=before_spec.cv_mode)
    _emit_progress(progress_callback, translate(
        "CVMessages",
        "Каталог готов: {count} типов шагов.",
    ).format(count=len(catalog)))
    _raise_if_cancelled(cancel_requested)
    suggestion = tuner.suggest_pipeline(
        image,
        catalog=catalog,
        current_spec=serialize_pipeline_spec(before_spec),
        runtime_summary=_runtime_summary_for_panel(panel),
        user_goal=user_goal,
        request_image=request_image,
        progress_callback=progress_callback,
        cancel_requested=cancel_requested,
    )
    _emit_progress(progress_callback, translate(
        "CVMessages",
        "Проверяем и нормализуем черновик цепочки.",
    ))
    return build_pipeline_draft_from_suggestion(
        suggestion,
        before_spec=before_spec,
        image=image,
        catalog=catalog,
        mode_snapshot=_current_mode_snapshot(panel),
    )


def _emit_progress(
    progress_callback: Optional[Callable[[str], None]],
    message: str,
) -> None:
    if progress_callback is None:
        return
    try:
        progress_callback(str(message or "").strip())
    except Exception:
        logger.debug("Pipeline VLM progress callback failed", exc_info=True)


def _raise_if_cancelled(cancel_requested: Optional[Callable[[], bool]]) -> None:
    if cancel_requested is None:
        return
    try:
        cancelled = bool(cancel_requested())
    except Exception:
        cancelled = False
    if cancelled:
        from llm.core.errors import LLMCancelledError

        raise LLMCancelledError("VLM pipeline draft request cancelled")


def dry_run_pipeline_draft(panel, draft: PipelineDraft) -> PipelineDraftDryRunResult:
    image, _request_image, _context_image = prepare_tuning_images(panel)
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        return PipelineDraftDryRunResult(
            ok=False,
            error=translate("CVMessages", "Нет изображения для dry-run проверки."),
        )
    if draft.validation_errors:
        return PipelineDraftDryRunResult(
            ok=False,
            error=translate("CVMessages", "Черновик содержит ошибки валидации."),
            warnings=list(draft.validation_errors),
        )
    try:
        frame = CVFrame.from_roi_image(image.copy())
        final_frame, trace = run_pipeline_on_frame_traced(frame, draft.spec, panel=panel)
        metrics = dict(getattr(final_frame, "metrics", {}) or {})
        warnings = [str(item) for item in list(metrics.get("warnings", []) or [])]
        trace_summary = [
            {
                "idx": item.get("idx"),
                "type": item.get("type"),
                "ms": item.get("ms"),
                "mask_cov": item.get("mask_cov"),
            }
            for item in list(trace or [])
            if isinstance(item, dict)
        ]
        return PipelineDraftDryRunResult(
            ok=True,
            warnings=warnings,
            steps_run=len(trace_summary),
            trace_summary=trace_summary,
            metrics_summary=_compact_metrics(metrics),
        )
    except Exception as exc:
        logger.debug("VLM pipeline draft dry-run failed", exc_info=exc)
        return PipelineDraftDryRunResult(ok=False, error=str(exc))


def pipeline_draft_stale_reasons(panel, draft: PipelineDraft) -> List[str]:
    reasons: List[str] = []
    current_spec = _current_pipeline_spec(panel)
    if draft.before_spec_hash and draft.before_spec_hash != pipeline_spec_hash(current_spec):
        reasons.append(translate("CVMessages", "Текущая цепочка изменилась после VLM-запроса."))
    if draft.catalog_hash and draft.catalog_hash != catalog_hash(
        build_pipeline_catalog(cv_mode=current_spec.cv_mode)
    ):
        reasons.append(translate("CVMessages", "Каталог операций изменился после VLM-запроса."))

    if draft.image_hash:
        try:
            image, _request_image, _context_image = prepare_tuning_images(panel)
            current_image_hash = image_hash(image)
        except Exception:
            current_image_hash = ""
        if not current_image_hash:
            reasons.append(translate(
                "CVMessages",
                "Не удалось проверить текущее изображение или область обработки для "
                "применения черновика.",
            ))
        elif current_image_hash != draft.image_hash:
            reasons.append(translate(
                "CVMessages",
                "Изображение или область обработки изменились после VLM-запроса.",
            ))

    current_mode = _current_mode_snapshot(panel)
    current_ui_mode = str(current_mode.get("ui_mode", "") or "")
    current_algo_mode = str(current_mode.get("algo_mode", "") or "")
    if draft.ui_mode_key and current_ui_mode and current_ui_mode != draft.ui_mode_key:
        reasons.append(translate(
            "CVMessages",
            "Выбранный способ построения схемы изменился после VLM-запроса.",
        ))
    if draft.algo_mode_key and current_algo_mode and current_algo_mode != draft.algo_mode_key:
        reasons.append(translate(
            "CVMessages",
            "Режим выполнения обработки изменился после VLM-запроса.",
        ))
    return _dedupe(reasons)


def is_pipeline_draft_stale(panel, draft: PipelineDraft) -> bool:
    return bool(pipeline_draft_stale_reasons(panel, draft))


def catalog_hash(
    catalog: Mapping[str, Any] | None = None,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> str:
    return _json_hash(dict(catalog or build_pipeline_catalog(cv_mode=cv_mode)))


def pipeline_spec_hash(spec: PipelineSpec | None) -> str:
    return _json_hash(serialize_pipeline_spec(spec or PipelineSpec()))


def image_hash(image: Optional[np.ndarray]) -> str:
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        return ""
    digest = hashlib.sha1(usedforsecurity=False)
    digest.update(str(tuple(image.shape)).encode("ascii", "ignore"))
    digest.update(str(image.dtype).encode("ascii", "ignore"))
    digest.update(np.ascontiguousarray(image).tobytes())
    return digest.hexdigest()


def _current_mode_snapshot(panel) -> Dict[str, str]:
    try:
        from ..panel.constants import (
            get_current_algo_mode_key,
            get_current_algo_ui_mode,
        )

        return {
            "ui_mode": str(get_current_algo_ui_mode(panel) or ""),
            "algo_mode": str(get_current_algo_mode_key(panel) or ""),
        }
    except Exception:
        return {"ui_mode": "", "algo_mode": ""}


def _current_pipeline_spec(panel) -> PipelineSpec:
    editor = getattr(panel, "pipeline_linear_editor", None)
    if editor is None:
        editor = getattr(panel, "linear_pipeline_editor", None)
    if editor is None:
        editor = getattr(panel, "pipeline_editor", None)
    getter = getattr(editor, "get_spec", None)
    if callable(getter):
        try:
            spec = getter()
            if isinstance(spec, PipelineSpec):
                return spec
        except Exception:
            pass
    try:
        return load_pipeline_spec(panel)
    except Exception:
        return PipelineSpec()


def _runtime_summary_for_panel(panel) -> Dict[str, Any]:
    trace = getattr(panel, "_pipeline_step_previews", None)
    items: List[Dict[str, Any]] = []
    for item in list(trace or [])[:12]:
        if not isinstance(item, dict):
            continue
        items.append(
            {
                "idx": item.get("idx"),
                "type": item.get("type"),
                "family": item.get("family"),
                "ms": item.get("ms"),
                "mask_cov": item.get("mask_cov"),
                "img_in_kind": item.get("img_in_kind"),
                "compat_warnings": list(item.get("compat_warnings", []) or []),
                "compat_adapters": list(item.get("compat_adapters", []) or []),
            }
        )
    metrics = dict(getattr(panel, "last_metrics", {}) or {})
    return {"last_trace": items, "last_metrics": _compact_metrics(metrics)}


def _compact_metrics(metrics: Mapping[str, Any]) -> Dict[str, Any]:
    allowed = {
        "pipeline_steps",
        "warnings",
        "mask_coverage",
        "contours_count",
        "detections",
        "elements",
        "text",
        "ocr_text",
        "spatial_payloads_remapped_to_base",
        "spatial_payload_space",
    }
    out: Dict[str, Any] = {}
    for key, value in dict(metrics or {}).items():
        if key not in allowed and not str(key).endswith((".mask_coverage", ".contours_count")):
            continue
        out[str(key)] = _jsonable_compact_value(value)
    return out


def _jsonable_compact_value(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return {"shape": tuple(int(item) for item in value.shape), "dtype": str(value.dtype)}
    if isinstance(value, (list, tuple)):
        if len(value) > 8:
            return {"count": len(value), "sample": [_jsonable_compact_value(item) for item in list(value)[:3]]}
        return [_jsonable_compact_value(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _jsonable_compact_value(item)
            for key, item in list(value.items())[:20]
        }
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _descriptor_family(descriptor) -> str:
    if descriptor is None:
        return ""
    family = getattr(descriptor, "family", "")
    return str(getattr(family, "value", family) or "")


def _port_list(ports) -> List[Dict[str, Any]]:
    output: List[Dict[str, Any]] = []
    for port in tuple(ports or ()):
        kind = getattr(port, "kind", "")
        output.append(
            {
                "key": str(getattr(port, "key", "") or ""),
                "kind": str(getattr(kind, "value", kind) or ""),
                "optional": bool(getattr(port, "optional", False)),
            }
        )
    return output


def _param_to_catalog_item(param) -> Dict[str, Any]:
    choices = [
        {
            "value": getattr(choice, "value", None),
            "label": str(getattr(choice, "label", "") or ""),
        }
        for choice in tuple(getattr(param, "choices", ()) or ())
    ]
    return {
        "name": str(getattr(param, "name", "") or ""),
        "kind": str(getattr(param, "kind", "") or ""),
        "default": getattr(param, "default", None),
        "min": getattr(param, "min_value", None),
        "max": getattr(param, "max_value", None),
        "step": getattr(param, "step", None),
        "choices": choices,
        "help": str(getattr(param, "help", "") or ""),
    }


def _json_hash(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(
        raw.encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()


def _safe_confidence(value: Any) -> float:
    try:
        result = float(value)
    except Exception:
        return 0.0
    if not math.isfinite(result):
        return 0.0
    return max(0.0, min(1.0, result))


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    out = []
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out
