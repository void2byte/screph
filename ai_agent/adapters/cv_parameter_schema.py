"""Project the CV owner's ParamDef contract into a finite JSON patch schema."""

from __future__ import annotations

from typing import Any

from screen_selector.cv.methods.core.param_normalization import (
    normalize_params_against_schema,
)
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel


def method_parameter_contract(panel: object, mode: str) -> tuple:
    catalog_mode = cv_method_catalog_mode_for_panel(
        panel, context="CVAgent.method_parameters"
    )
    if catalog_mode is None:
        raise ValueError("agent.cv.method_catalog_unavailable")
    method = get_method(mode, cv_mode=catalog_mode)
    if method is None:
        raise ValueError("agent.cv.method_unavailable")
    definitions = tuple(method.get_params_schema(panel) or ())
    defaults = dict(method.get_default_params(panel) or {})
    if not definitions:
        raise ValueError("agent.cv.method_parameters_unavailable")
    properties = {}
    for param in definitions:
        if method.step_type == "python_code":
            from .cv_pipeline_authoring import PROTECTED_CODE_PARAMS
            if param.name in PROTECTED_CODE_PARAMS:
                continue
        value_schema = _parameter_schema(param, step_type=method.step_type)
        if value_schema is not None:
            properties[param.name] = value_schema
    patch_schema = {
        "type": "object",
        "additionalProperties": False,
        "minProperties": 1,
        "maxProperties": 32,
        "properties": properties,
    }
    if method.step_type == "layout_regions":
        from vision.cv_algorithms.layout_regions import layout_rules_definitions
        patch_schema["$defs"] = layout_rules_definitions()
    return catalog_mode.value, definitions, defaults, patch_schema


def normalized_parameters(definitions, defaults, values) -> dict[str, Any]:
    return normalize_params_against_schema(
        definitions,
        values,
        defaults=defaults,
        include_defaults=True,
    )


def _parameter_schema(param, *, step_type: str = "") -> dict | None:
    if step_type == "graph_input" and param.name == "name":
        return {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$"}
    if step_type == "place_roi_masks" and param.name == "mask_key":
        return {"type": "string", "minLength": 1, "maxLength": 64}
    if (step_type, param.name) in {("condition_value", "path"), ("extract_value", "path"),
                                    ("condition_text", "text")}:
        return {"type": "string", "maxLength": 4096}
    if step_type == "condition_value" and param.name == "expected":
        return {"type": ["string", "number", "boolean", "null"], "maxLength": 4096}
    if step_type == "layout_regions" and param.name == "rules" and param.kind == "json":
        return {"$ref": "#/$defs/layout_rules"}
    if param.kind in {"int", "float"}:
        schema = {"type": "integer" if param.kind == "int" else "number"}
        if param.min_value is not None:
            schema["minimum"] = param.min_value
        if param.max_value is not None:
            schema["maximum"] = param.max_value
        if param.step not in (None, 0):
            schema["x-value-step"] = param.step
            schema["x-value-origin"] = (
                param.min_value if param.min_value is not None else 0
            )
        if param.value_rule:
            schema["x-value-rule"] = param.value_rule
        return schema
    if param.kind == "bool":
        return {"type": "boolean"}
    choices = [choice.value for choice in param.choices]
    if choices and param.kind == "choice":
        return {"enum": choices}
    if choices and param.kind == "multi_choice":
        return {
            "type": "array",
            "items": {"enum": choices},
            "uniqueItems": True,
            "maxItems": len(choices),
        }
    if step_type == "text_anchor_region" and param.kind == "str":
        if param.name in {"left_anchor", "right_anchor", "top_anchor", "bottom_anchor"}:
            return {"type": "string", "maxLength": 120}
    if (step_type in {"text_ocr", "text_anchor_region"}
            and param.kind == "str" and param.name == "language"):
        return {"type": "string", "maxLength": 32,
                "pattern": "^[A-Za-z0-9+_-]*$"}
    # Free text can contain model paths, provider settings or expressions.
    # These remain editable in the owning UI, outside this finite tool contract.
    return None
