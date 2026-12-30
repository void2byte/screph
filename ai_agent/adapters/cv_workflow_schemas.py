"""Finite model inputs for CV authoring and observation.

The CV editor and method registry still validate operation semantics.  These
schemas only bound what the model may propose through AgentToolSession.
"""

from __future__ import annotations

from copy import deepcopy

from screen_selector.cv.programmable.contracts import AI_INPUT_KINDS, AI_OUTPUT_KINDS, KINDS as _OPERATION_KINDS


_EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}
_KEY = {"type": "string", "minLength": 1, "maxLength": 96}
_SCALAR = {"type": ["string", "number", "boolean", "null"], "maxLength": 256}
_PARAMS = {
    "type": "object", "maxProperties": 24,
    "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_]{0,79}$"},
    "additionalProperties": {"oneOf": [_SCALAR,
        {"type": "array", "maxItems": 32, "items": _SCALAR}]},
    "properties": {"rules": {"$ref": "#/$defs/layout_rules"},
                   "seed_bbox": {"type": "array", "minItems": 4, "maxItems": 4,
                                 "items": {"type": "number", "minimum": 0, "maximum": 100000}}},
}
_STEP = {
    "oneOf": [_KEY, {"type": "object", "additionalProperties": False,
                     "required": ["step_type"],
                     "properties": {"step_type": _KEY, "params": {"$ref": "#/$defs/step_params"},
                                    "enabled": {"type": "boolean"}}}]
}
_PORT = {"type": "object", "additionalProperties": False, "required": ["key", "kind"],
         "properties": {"key": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$"},
                        "kind": {"enum": list(_OPERATION_KINDS)},
                        "optional": {"type": "boolean"}}}
_CONTRACT = {"type": "object", "additionalProperties": False,
             "required": ["version", "inputs", "outputs"],
             "properties": {"version": {"const": 1},
                            "inputs": {"type": "array", "minItems": 1, "maxItems": len(_OPERATION_KINDS), "items": _PORT},
                            "outputs": {"type": "array", "minItems": 1, "maxItems": len(_OPERATION_KINDS), "items": _PORT}}}


def _named_ports(kinds, *, inputs):
    properties = {**_PORT["properties"], "kind": {"enum": list(kinds)}}
    if not inputs:
        properties["optional"] = {"const": False}
    return {"type": "array", "minItems": 1, "items": {**_PORT, "properties": properties}}


_AI_GRAPH_SETTINGS = {
    "contract": {
        **_CONTRACT,
        "properties": {"version": {"const": 1},
                       "inputs": _named_ports(AI_INPUT_KINDS, inputs=True),
                       "outputs": _named_ports(AI_OUTPUT_KINDS, inputs=False)},
    },
    "instruction": {"type": "string", "maxLength": 4096},
}
_GRAPH_PARAMS = {**_PARAMS, "properties": {
    **_PARAMS["properties"], **_AI_GRAPH_SETTINGS,
    "arguments": {"type": "object", "maxProperties": 32, "additionalProperties": _SCALAR},
    "stop_condition": {"type": ["object", "null"], "additionalProperties": False,
                       "properties": {"path": {"type": "string", "maxLength": 256},
                                      "operator": _KEY, "expected": _SCALAR}},
    **{key: {**_SCALAR, "maxLength": 4096} for key in ("path", "text", "expected")},
}}
_CODE_SETTINGS = {"timeout_seconds": {"type": "number", "minimum": 0.1, "maximum": 300},
                  "memory_limit_mb": {"type": "integer", "minimum": 128, "maximum": 8192},
                  "title": {"type": "string", "maxLength": 120}}
_PUBLICATION = {
    "source": {"type": "string", "minLength": 1, "maxLength": 65536},
    "expected_source_revision": {"type": "integer", "minimum": 0},
}
_GRAPH_PUBLICATION = {
    "type": "object", "additionalProperties": False,
    "required": ["op", "node_id", *_PUBLICATION],
    "properties": {"op": {"const": "publish_code"}, "node_id": _KEY, **_PUBLICATION},
}
_GRAPH_NODE = {
    "oneOf": [
        _KEY,
        {"type": "object", "additionalProperties": False, "required": ["node_type"],
         "properties": {"node_type": _KEY, "title": {"type": "string", "maxLength": 120},
                        "params": _GRAPH_PARAMS, "seed_image_id": _KEY}},
    ]
}
_PIPELINE_OPERATION = {
    "type": "object", "additionalProperties": False, "required": ["op"],
    "properties": {
        "op": {"enum": ["append", "remove_type", "replace_all", "update_step", "publish_code"]},
        "steps": {"type": "array", "minItems": 1, "maxItems": 24,
                  "items": {"$ref": "#/$defs/linear_step"}},
        "step": _KEY, "step_id": _KEY,
        "params": {"$ref": "#/$defs/step_params"}, "enabled": {"type": "boolean"},
        **_PUBLICATION,
        "contract": _CONTRACT, **_CODE_SETTINGS,
    },
}
_GRAPH_OPERATION = {
    "type": "object", "required": ["op"], "maxProperties": 14,
    "properties": {
        "op": {"enum": ["add_node", "insert_node", "remove_node", "remove_type", "update_node", "connect", "disconnect", "disconnect_edge", "move_node", "move_edge", "auto_layout"]},
        "node_id": _KEY, "node_type": _KEY, "edge_id": _KEY, "as": _KEY,
        "title": {"type": "string", "maxLength": 120}, "params": _GRAPH_PARAMS,
        "enabled": {"type": "boolean"},
        "source_node_id": _KEY, "source_port_key": _KEY,
        "target_node_id": _KEY, "target_port_key": _KEY,
        "seed_image_id": _KEY,
        "input_port_key": {**_KEY, "description": "insert_node input on the inserted node"},
        "output_port_key": {**_KEY, "description": "insert_node output on the inserted node"},
        "input_order": {"type": "integer", "minimum": 0,
                        "description": "Zero-based wire position on the target input for connect or move_edge"},
        "reconnect": {"type": "boolean"},
        "position": {"type": "array", "minItems": 2, "maxItems": 2,
                     "items": {"type": "number", "minimum": -100000, "maximum": 100000}},
        "horizontal_spacing": {"type": "number", "minimum": 40, "maximum": 520},
        "vertical_spacing": {"type": "number", "minimum": 40, "maximum": 360},
    },
    "additionalProperties": False,
}

def _interface(**fields):
    return {"type": "array", "maxItems": 32, "items": {
        "type": "object", "additionalProperties": False,
        "required": ["key", "label", "node_id", *fields],
        "properties": {"key": _KEY, "label": {"type": "string", "maxLength": 120},
                       "node_id": _KEY, **fields}}}


_DEFINITION_PATCH = {
    "type": "object", "additionalProperties": False,
    "required": ["op", "node_id", "expected_revision", "operations"],
    "properties": {
        "op": {"const": "patch_definition"}, "node_id": _KEY,
        "expected_revision": {"type": "integer", "minimum": 1},
        "independent": {"type": "boolean"},
        "operations": {"type": "array", "maxItems": 32, "items": {"$ref": "#/$defs/graph_operation"}},
        "inputs": _interface(kind=_KEY), "outputs": _interface(kind=_KEY, port=_KEY),
        "parameters": _interface(parameter=_KEY),
    },
}


_SCHEMAS = {
    "cv.validate_pipeline": _EMPTY,
    "cv.summarize_runtime_trace": _EMPTY,
    "cv.explain_result_artifacts": _EMPTY,
    "cv.create_pipeline_draft": {
        "type": "object", "additionalProperties": False, "required": ["steps"],
        "properties": {"steps": {"type": "array", "minItems": 1, "maxItems": 24, "items": {"$ref": "#/$defs/linear_step"}}},
    },
    "cv.patch_pipeline_spec": {
        "type": "object", "additionalProperties": False, "required": ["operations"],
        "properties": {"operations": {"type": "array", "minItems": 1, "maxItems": 24, "items": _PIPELINE_OPERATION}},
    },
    "cv.review_pipeline_code": {
        "type": "object", "additionalProperties": False,
        # Both digests and exactly one target. Provider tools disallow root oneOf.
        "required": ["source_digest", "source_contract_digest"],
        "minProperties": 3, "maxProperties": 3,
        "properties": {"step_id": _KEY, "node_id": _KEY,
                       "source_digest": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                       "source_contract_digest": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
    },
    "cv.create_graph_draft": {
        "type": "object", "additionalProperties": False, "required": ["nodes"],
        "properties": {"nodes": {"type": "array", "minItems": 1, "maxItems": 32, "items": _GRAPH_NODE},
                       "auto_connect": {"type": "boolean"},
                       "execution_family": {"enum": ["frame", "temporal"]}},
    },
    "cv.patch_graph_spec": {
        "type": "object", "additionalProperties": False, "required": ["operations"],
        "properties": {"operations": {"type": "array", "minItems": 1, "maxItems": 32,
                                      "items": {"oneOf": [{"$ref": "#/$defs/graph_operation"}, _GRAPH_PUBLICATION,
                                                          {"$ref": "#/$defs/body_1"}]}}},
    },
}


def cv_workflow_input_schemas() -> dict[str, dict]:
    """Schema overrides for existing CV actions; registry integration is explicit."""
    from vision.cv_algorithms.layout_regions import layout_rules_definitions
    schemas = deepcopy(_SCHEMAS)
    for kind in ("cv.create_graph_draft", "cv.patch_graph_spec",
                 "cv.create_pipeline_draft", "cv.patch_pipeline_spec"):
        schemas[kind]["$defs"] = layout_rules_definitions()
        if kind == "cv.patch_graph_spec":
            from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import MAX_DEFINITION_DEPTH

            definitions = schemas[kind]["$defs"]
            definitions["graph_operation"] = deepcopy(_GRAPH_OPERATION)
            # Keep the tool schema finite and as deep as an authored definition.
            for depth in range(1, MAX_DEFINITION_DEPTH + 1):
                body = deepcopy(_DEFINITION_PATCH)
                if depth < MAX_DEFINITION_DEPTH:
                    operations = body["properties"]["operations"]
                    operations["items"] = {"oneOf": [
                        operations["items"], {"$ref": f"#/$defs/body_{depth + 1}"}
                    ]}
                definitions[f"body_{depth}"] = body
        if "pipeline" in kind:
            schemas[kind]["$defs"].update(linear_step=deepcopy(_STEP), step_params=deepcopy(_PARAMS))
    return schemas
