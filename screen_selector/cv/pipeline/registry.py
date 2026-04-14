from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from ..methods.core.output_modes import DEFAULT_OUTPUT_MODES, normalize_output_modes


@dataclass(frozen=True)
class Choice:
    value: Any
    label: str


@dataclass(frozen=True)
class ParamDef:
    name: str
    label: str
    kind: str  # "int" | "float" | "bool" | "choice" | "multi_choice" | "str"
    default: Any
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    step: Optional[float] = None
    choices: Tuple[Choice, ...] = ()

@dataclass(frozen=True)
class StepDefinition:
    type: str
    title: str
    params: Tuple[ParamDef, ...] = ()
    default_params: Dict[str, Any] = field(default_factory=dict)


_GENERIC_PARAM_ALIASES: Dict[str, str] = {
    "t1": "threshold1",
    "t2": "threshold2",
    "iters": "iterations",
    "kmeans_k": "k",
}

_STEP_PARAM_ALIASES: Dict[str, Dict[str, str]] = {
    "grabcut": {
        "gc_iters": "iterations",
    },
    "contours_detect": {
        "area_min": "contour_area_min",
        "area_max": "contour_area_max",
        "circularity_min": "contour_circ_min",
    },
    "hough_lines": {
        "hough_min_len": "min_line_length",
        "hough_max_gap": "max_line_gap",
    },
    "hough_circles": {
        "hough_dp": "dp",
        "hough_min_dist": "min_dist",
    },
    "connected_components": {
        "cc_area_min": "area_min",
        "cc_area_max": "area_max",
    },
    "mser": {
        "mser_delta": "delta",
        "mser_min_area": "min_area",
        "mser_max_area": "max_area",
    },
    "text_ocr": {
        "ocr_psm": "psm",
        "tesseract_psm": "psm",
        "ocr_oem": "oem",
        "tesseract_oem": "oem",
        "ocr_preprocess": "preprocess",
        "ocr_invert": "invert",
        "ocr_scale": "scale",
        "ocr_conf_min": "conf_min",
        "ocr_dpi": "dpi",
        "language": "language",
        "lang": "language",
        "langs": "language",
        "ocr_language": "language",
        "ocr_lang": "language",
        "tesseract_lang": "language",
    },
}


def get_step_title(step_type: str) -> str:
    d = get_step_definitions_from_registry().get(step_type)
    return d.title if d else str(step_type)


def _expand_range_aliases(mapped: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(mapped or {})
    for source_key, min_key, max_key in (
        ("h", "h_min", "h_max"),
        ("s", "s_min", "s_max"),
        ("v", "v_min", "v_max"),
    ):
        value = out.get(source_key)
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            out.setdefault(min_key, value[0])
            out.setdefault(max_key, value[1])
    return out


def _remap_legacy_param_names(step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
    mapped: Dict[str, Any] = {}
    per_step = _STEP_PARAM_ALIASES.get(str(step_type or "").strip(), {})
    for raw_key, value in dict(params or {}).items():
        key = str(raw_key or "").strip()
        if not key:
            continue
        key = _GENERIC_PARAM_ALIASES.get(key, key)
        key = per_step.get(key, key)
        mapped[key] = value
    return _expand_range_aliases(mapped)


def _normalize_output_mode_aliases(params: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(params or {})
    raw_output_mode = normalized.get("output_mode")
    output_mode = normalize_output_modes(raw_output_mode, default=())
    if bool(normalized.get("simple_cut", False)) and not output_mode:
        normalized["output_mode"] = ["cutout"]
        return normalized
    if raw_output_mode is not None:
        normalized["output_mode"] = list(
            normalize_output_modes(raw_output_mode, default=DEFAULT_OUTPUT_MODES)
        )
    return normalized


def remap_step_param_aliases(step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return _normalize_output_mode_aliases(
        _remap_legacy_param_names(step_type, params)
    )


def normalize_step_params(step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
    definition = get_step_definitions_from_registry().get(step_type)
    remapped = remap_step_param_aliases(step_type, params)
    if definition is None:
        return remapped

    defaults = dict(getattr(definition, "default_params", {}) or {})
    allowed_names = {
        str(getattr(param, "name", "") or "").strip()
        for param in tuple(getattr(definition, "params", ()) or ())
        if str(getattr(param, "name", "") or "").strip()
    }
    if not allowed_names:
        defaults.update(remapped)
        return defaults

    normalized = dict(defaults)
    for key, value in remapped.items():
        if key in allowed_names:
            normalized[key] = value
    return normalized


def merge_params_with_defaults(step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return normalize_step_params(step_type, params)


def get_step_definitions_from_registry() -> Dict[str, StepDefinition]:
    """Build step definitions directly from the methods registry."""
    from ..methods.core.registry import get_all_methods

    resolved: Dict[str, StepDefinition] = {}
    for method in get_all_methods():
        step_type = str(getattr(method, "step_type", "") or "").strip()
        if not step_type:
            continue
        definition = method.get_step_definition()
        if definition is not None:
            resolved[step_type] = definition
    return resolved


def get_step_definitions() -> Dict[str, StepDefinition]:
    """Public step definitions API backed by the methods registry."""
    return get_step_definitions_from_registry()


def get_step_descriptors_from_registry() -> Dict[str, Any]:
    output: Dict[str, Any] = {}
    from ..methods.core.registry import get_pipeline_methods

    for method in get_pipeline_methods():
        step_type = str(getattr(method, "step_type", "") or "").strip()
        if not step_type:
            continue
        output[step_type] = method.get_descriptor()
    return output

