"""Typed parameter descriptions shared by sequence controls and graph authoring."""

from math import isfinite

from jsonschema import Draft202012Validator


def provider_parameter_contract(descriptor):
    properties = {}
    for param in descriptor.params:
        if param.kind == "choice":
            properties[param.name] = {"type": "string", "enum": [value for value, _ in param.choices]}
            continue
        if param.kind not in {"int", "float", "bool"}:
            continue
        schema = {"type": {"int": "integer", "float": "number", "bool": "boolean"}[param.kind]}
        if param.min_value is not None:
            schema["minimum"] = param.min_value
        if param.max_value is not None:
            schema["maximum"] = param.max_value
        properties[param.name] = schema
    return {"type": "object", "additionalProperties": False, "properties": properties}


def graph_parameter_contract(descriptor):
    contract = provider_parameter_contract(descriptor)
    properties = contract["properties"]
    properties.update(
        provider_id={"const": descriptor.provider_id},
        history_frames={"type": "integer", "minimum": 0},
        future_frames={"type": "integer", "minimum": 0},
    )
    if descriptor.requires_seed_bbox:
        properties.update(
            track_id={"type": "string", "minLength": 1, "maxLength": 128},
            seed_bbox={"type": "array", "minItems": 4, "maxItems": 4,
                       "items": {"type": "number", "minimum": 0}},
        )
    return contract


def validate_graph_parameters(descriptor, params):
    error = next(Draft202012Validator(graph_parameter_contract(descriptor)).iter_errors(params), None)
    if error is not None:
        raise ValueError(f"{descriptor.provider_id} {error.json_path}: {error.message}")
    for param in descriptor.params:
        if param.name not in params:
            continue
        value = params[param.name]
        if isinstance(value, float) and not isfinite(value):
            raise ValueError(f"{param.name} must be finite.")
        if param.value_rule == "odd_int" and value % 2 != 1:
            raise ValueError(f"{param.name} must be odd.")
