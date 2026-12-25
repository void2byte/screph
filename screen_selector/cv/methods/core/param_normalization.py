from __future__ import annotations

import math
import json
from typing import Any, Dict, Mapping, Sequence, Tuple

from .output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes
from .schema import ParamDef
from ...app_mode import AppMode

_SKIP = object()


def parse_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return _SKIP


def coerce_multi_choice_value(param: ParamDef, value: Any) -> list[Any]:
    choices = tuple(getattr(param, "choices", ()) or ())
    allowed_by_value = {
        str(getattr(choice, "value", "") or "").strip().lower(): getattr(
            choice, "value", ""
        )
        for choice in choices
    }
    if str(getattr(param, "name", "") or "").strip() == "output_mode":
        selected = normalize_output_modes(
            value,
            default=getattr(param, "default", DEFAULT_OUTPUT_MODES),
        )
        return [allowed_by_value[mode] for mode in selected if mode in allowed_by_value]

    raw_items = value if isinstance(value, (list, tuple, set)) else [value]
    normalized_raw = {
        str(item or "").strip().lower()
        for item in raw_items
        if str(item or "").strip()
    }
    return [
        getattr(choice, "value", "")
        for choice in choices
        if str(getattr(choice, "value", "") or "").strip().lower() in normalized_raw
        or str(getattr(choice, "label", "") or "").strip().lower() in normalized_raw
    ]


def _align_to_step(value: float, *, minimum: float | None, step: float | None) -> float:
    if step in (None, 0):
        return value
    origin = minimum if minimum is not None else 0.0
    try:
        delta = (value - origin) / float(step)
        if delta >= 0:
            steps = math.floor(delta + 0.5)
        else:
            steps = math.ceil(delta - 0.5)
    except Exception:
        return value
    return origin + steps * float(step)


def clamp_param_value(param: ParamDef, value: Any) -> Any:
    kind = str(getattr(param, "kind", "") or "").strip()
    minimum = getattr(param, "min_value", None)
    maximum = getattr(param, "max_value", None)
    step = getattr(param, "step", None)

    if kind == "int":
        number = int(value)
        aligned = _align_to_step(float(number), minimum=minimum, step=step)
        number = int(round(aligned))
        if minimum is not None:
            number = max(int(round(float(minimum))), number)
        if maximum is not None:
            number = min(int(round(float(maximum))), number)
        return number

    if kind == "float":
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{param.name} must be finite")
        decimals = getattr(param, "decimals", None)
        if decimals is not None:
            number = round(number, int(decimals))
        if minimum is not None:
            number = max(float(minimum), number)
        if maximum is not None:
            number = min(float(maximum), number)
        return number

    if kind == "multi_choice":
        return list(value if isinstance(value, (list, tuple, set)) else [value])

    return value


def coerce_param_value(param: ParamDef, value: Any) -> Any:
    kind = str(getattr(param, "kind", "") or "").strip()
    if kind == "json":
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > 65536:
            raise ValueError(f"{param.name} JSON exceeds 64 KiB")
        def check(node, depth=0):
            if depth > 16:
                raise ValueError(f"{param.name} JSON nesting exceeds 16 levels")
            if isinstance(node, dict):
                if any(not isinstance(key, str) for key in node):
                    raise ValueError(f"{param.name} JSON object keys must be strings")
                return 1 + sum(check(item, depth+1) for item in node.values())
            if isinstance(node, (list, tuple)):
                return 1 + sum(check(item, depth+1) for item in node)
            return 1
        if check(value) > 4096:
            raise ValueError(f"{param.name} JSON exceeds 4096 values")
        return json.loads(encoded)
    try:
        if kind == "int":
            try:
                return int(value)
            except Exception:
                return int(float(value))
        if kind == "float":
            return float(value)
        if kind == "bool":
            return parse_bool(value)
        if kind == "choice":
            if value is None:
                return _SKIP
            raw_text = str(value).strip().lower()
            for choice in tuple(getattr(param, "choices", ()) or ()):
                if value == getattr(choice, "value", None):
                    return choice.value
                if raw_text == str(getattr(choice, "value", "")).strip().lower():
                    return choice.value
                if raw_text == str(getattr(choice, "label", "")).strip().lower():
                    return choice.value
            return _SKIP
        if kind == "multi_choice":
            return coerce_multi_choice_value(param, value)
        if kind == "str":
            return str(value or "")
    except Exception:
        return _SKIP
    return value


def normalize_params_against_schema(
    schema: Sequence[ParamDef] | Tuple[ParamDef, ...],
    params: Mapping[str, Any] | None,
    *,
    defaults: Mapping[str, Any] | None = None,
    include_defaults: bool = False,
) -> Dict[str, Any]:
    raw = dict(params or {})
    fallback_defaults = dict(defaults or {})
    normalized: Dict[str, Any] = {}
    for param in tuple(schema or ()):
        key = str(getattr(param, "name", "") or "").strip()
        if not key:
            continue
        if key in raw:
            source_value = raw.get(key)
        elif include_defaults:
            source_value = fallback_defaults.get(key, getattr(param, "default", None))
        else:
            continue
        coerced = coerce_param_value(param, source_value)
        if coerced is _SKIP:
            continue
        normalized[key] = clamp_param_value(param, coerced)
    return normalized


def normalize_external_cv_params(
    mode: str,
    params: Mapping[str, Any] | None,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
    schema: Sequence[ParamDef] | Tuple[ParamDef, ...] | None = None,
) -> Dict[str, Any]:
    """Normalize params entering CV from import, presets, VLM, or auto-tune.

    Internal editor state and pipeline specs should use canonical schema names.
    Legacy aliases stay concentrated here and in the pipeline registry
    normalizer, so runtime/UI code does not grow method-local compatibility maps.
    """
    raw = dict(params or {})
    if not raw:
        return {}

    from .registry import get_method

    method = get_method(mode, cv_mode=cv_mode) if mode else None
    if schema is None and method is not None:
        schema = tuple(method.get_params_schema(None) or ())

    step_type = str(getattr(method, "step_type", "") or "").strip() if method else ""
    if step_type:
        from ...pipeline.registry import remap_step_param_aliases

        raw = remap_step_param_aliases(step_type, raw)

    schema_by_name = {
        str(getattr(param, "name", "") or "").strip(): param
        for param in tuple(schema or ())
        if str(getattr(param, "name", "") or "").strip()
    }
    normalized: Dict[str, Any] = {}
    for raw_key, value in raw.items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        param = schema_by_name.get(key)
        if param is None:
            continue
        coerced = coerce_param_value(param, value)
        if coerced is _SKIP:
            continue
        normalized[key] = clamp_param_value(param, coerced)
    return normalized


def normalize_external_params_for_mode(
    mode: str,
    params: Mapping[str, Any] | None,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
    schema: Sequence[ParamDef] | Tuple[ParamDef, ...] | None = None,
) -> Dict[str, Any]:
    """Compatibility wrapper for the explicit external CV param boundary."""
    return normalize_external_cv_params(
        mode,
        params,
        cv_mode=cv_mode,
        schema=schema,
    )
