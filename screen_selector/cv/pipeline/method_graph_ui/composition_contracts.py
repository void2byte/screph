"""Version-pinned graph definitions and their typed invocation interfaces."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from collections.abc import Mapping

from ..compiled_values import materialize_compiled_value
from .models import GraphPortSpec, deserialize_graph_spec, graph_spec_semantic_payload
from screph_process.messages import translate

COMPOSITION_NODES = ("graph_subgraph", "roi_map", "graph_repeat")
INPUT_KINDS = ("image", "mask", "contours", "detections", "elements", "text", "values", "bool")
OUTPUT_KINDS = INPUT_KINDS[:-1]
DEFINITION_SCHEMA = "screph.cv.graph_definition.v1"
MAX_DEFINITION_DEPTH = 4
MAX_DEFINITION_NODES = 512


def composition_defaults(node_type):
    if node_type == "graph_input":
        return {"name": "value", "kind": "values"}
    if node_type not in COMPOSITION_NODES:
        return None
    values = {"definition": None, "binding": "copy", "arguments": {}, "timeout_ms": 30000}
    if node_type == "roi_map":
        values.update(max_items=100, padding=0, on_error="stop")
    if node_type == "graph_repeat":
        values.update(max_iterations=5, stop_condition=None)
    return values


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", value):
        raise ValueError("Port/parameter names must start with a letter and contain letters, digits or underscores (1–64).")
    return value


def _bounded_tree(definition, depth=1, seen=()):
    if not isinstance(definition, Mapping) or depth > MAX_DEFINITION_DEPTH:
        raise ValueError("Graph definitions require an object and at most four nesting levels.")
    identity = definition.get("id")
    if identity in seen:
        raise ValueError("Recursive graph definitions are not allowed.")
    graph = definition.get("graph")
    if not isinstance(graph, Mapping):
        raise ValueError("Graph definition requires an embedded GraphSpec object.")
    nodes = graph.get("nodes", ())
    if not isinstance(nodes, (list, tuple)) or len(nodes) > MAX_DEFINITION_NODES:
        raise ValueError("Graph definition node limit exceeded.")
    count = len(nodes)
    for node in nodes:
        if isinstance(node, Mapping) and node.get("node_type") in COMPOSITION_NODES:
            params = node.get("params")
            if not isinstance(params, Mapping):
                raise ValueError("Nested operation parameters require an object.")
            count += _bounded_tree(params.get("definition"), depth + 1, (*seen, identity))
        if count > MAX_DEFINITION_NODES:
            raise ValueError("Nested graph definition node limit exceeded.")
    return count


def definition_digest(definition):
    _bounded_tree(definition)
    graph = deserialize_graph_spec(definition["graph"])
    if graph is None:
        raise ValueError("Graph definition contains an invalid GraphSpec.")
    semantic = {key: definition[key] for key in ("schema", "id", "revision", "inputs", "outputs", "parameters")}
    semantic["graph"] = graph_spec_semantic_payload(graph)
    return hashlib.sha256(json.dumps(semantic, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def publish_definition(graph, *, inputs, outputs, parameters=(), title="Схема", previous=None, independent=False):
    from .models import serialize_graph_spec
    result = {"schema": DEFINITION_SCHEMA, "id": str(uuid.uuid4()) if previous is None or independent else previous["id"],
              "revision": 1 if previous is None or independent else previous["revision"] + 1,
              "title": str(title), "graph": serialize_graph_spec(graph), "inputs": copy.deepcopy(list(inputs)),
              "outputs": copy.deepcopy(list(outputs)), "parameters": copy.deepcopy(list(parameters))}
    _bounded_tree(result)
    result["digest"] = definition_digest(result)
    validate_definition(result)
    return result


def revise_definition(graph, *, inputs, outputs, parameters, title, previous, independent=False):
    """A layout/title edit keeps the version; execution/interface edits publish a new one."""
    from .models import serialize_graph_spec
    validate_definition(previous)
    candidate = {**copy.deepcopy(previous), "graph": serialize_graph_spec(graph), "title": title,
                 "inputs": copy.deepcopy(inputs), "outputs": copy.deepcopy(outputs), "parameters": copy.deepcopy(parameters)}
    if not independent and definition_digest(candidate) == previous["digest"]:
        validate_definition(candidate)
        return candidate
    return publish_definition(graph, inputs=inputs, outputs=outputs, parameters=parameters,
                              title=title, previous=previous, independent=independent)


def copy_definition(definition):
    value, graph = validate_definition(definition)
    return publish_definition(graph, inputs=value["inputs"], outputs=value["outputs"], parameters=value["parameters"],
                              title=value["title"], independent=True)


def validate_definition(definition, *, compile_body=True):
    _bounded_tree(definition)
    value = materialize_compiled_value(definition)
    if set(value) != {"schema", "id", "revision", "title", "graph", "inputs", "outputs", "parameters", "digest"}:
        raise ValueError("Graph definition has missing or unknown fields.")
    if value["schema"] != DEFINITION_SCHEMA or not isinstance(value["id"], str) or not value["id"] or len(value["id"]) > 128:
        raise ValueError("Invalid graph definition identity/schema.")
    if type(value["revision"]) is not int or value["revision"] < 1 or not isinstance(value["title"], str) or len(value["title"]) > 256:
        raise ValueError("Invalid graph definition title/revision.")
    if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("Graph definition exceeds 4 MiB.")
    graph = deserialize_graph_spec(value["graph"])
    if graph is None or graph.execution_family != "frame":
        raise ValueError("A nested definition must be a frame graph.")
    nodes = {node.id: node for node in graph.nodes}
    for side in ("inputs", "outputs", "parameters"):
        entries = value[side]
        if not isinstance(entries, list) or len(entries) > 32 or side != "parameters" and not entries:
            raise ValueError("Graph interface must contain 1–32 inputs/outputs and at most 32 parameters.")
        names = [_key(entry.get("key")) for entry in entries if isinstance(entry, dict)]
        if len(names) != len(entries) or len(names) != len(set(names)):
            raise ValueError("Graph interface names must be unique.")
    input_sources = set()
    for entry in value["inputs"]:
        if set(entry) != {"key", "label", "kind", "node_id"} or entry["kind"] not in INPUT_KINDS or not isinstance(entry["label"], str):
            raise ValueError("Invalid graph input declaration.")
        source = nodes.get(entry["node_id"])
        if source is None or not source.enabled or source.id in input_sources:
            raise ValueError("Each graph input must bind one distinct enabled source node.")
        if source.node_type == "source_image":
            if entry["kind"] != "image":
                raise ValueError("Image source requires an image input.")
        elif source.node_type != "graph_input" or source.params != {"name": entry["key"], "kind": entry["kind"]}:
            raise ValueError("Graph input binding does not match its declared source.")
        input_sources.add(source.id)
    if any(node.enabled and node.node_type in {"source_image", "graph_input"} and node.id not in input_sources for node in graph.nodes):
        raise ValueError("Every nested source must be declared in the interface.")
    sink = nodes.get(graph.output_binding.result_node_id) if graph.output_binding else None
    if sink is None or not sink.enabled or sink.node_type != "result_output":
        raise ValueError("Nested graph needs an explicit result output.")
    output_ports = set()
    for entry in value["outputs"]:
        if set(entry) != {"key", "label", "kind", "port"} or entry["kind"] not in OUTPUT_KINDS or entry["port"] != entry["kind"] or not isinstance(entry["label"], str):
            raise ValueError("Nested outputs must bind distinct standard CV result channels.")
        if entry["port"] in output_ports or not any(edge.enabled and edge.target_node_id == sink.id and edge.target_port_key == entry["port"] for edge in graph.edges):
            raise ValueError("Nested output is duplicate or not connected to its result.")
        output_ports.add(entry["port"])
    parameter_targets = set()
    for entry in value["parameters"]:
        if set(entry) != {"key", "label", "node_id", "parameter"} or not isinstance(entry["label"], str):
            raise ValueError("Invalid exposed parameter.")
        node = nodes.get(entry["node_id"])
        if node is None or node.node_type in (*COMPOSITION_NODES, "graph_input", "python_code", "ai_request") or entry["parameter"] not in node.params:
            raise ValueError("Exposed parameter must address an existing operation parameter.")
        if type(node.params[entry["parameter"]]) not in (int, float, bool, str):
            raise ValueError("Only scalar operation parameters can be exposed.")
        target = (entry["node_id"], entry["parameter"])
        if target in parameter_targets:
            raise ValueError("An operation parameter can be exposed only once.")
        parameter_targets.add(target)
    if definition_digest(value) != value["digest"]:
        raise ValueError("Graph definition digest does not match its pinned contents.")
    if compile_body:
        from .compiler import compile_graph_spec
        plan = compile_graph_spec(graph)
        if not plan.compatible:
            raise ValueError("Nested graph is invalid: " + "; ".join(plan.issues))
    return value, graph


def validate_composition_params(node_type, params, *, compile_body=True):
    defaults = composition_defaults(node_type)
    if defaults is None:
        return None
    if not isinstance(params, Mapping) or set(params) - set(defaults):
        raise ValueError("Unknown graph composition parameters.")
    values = {**defaults, **materialize_compiled_value(params)}
    if node_type == "graph_input":
        _key(values["name"])
        if values["kind"] not in INPUT_KINDS:
            raise ValueError("Unknown graph input type.")
        return values
    definition, graph = validate_definition(values["definition"], compile_body=compile_body)
    if values["binding"] not in ("copy", "reference") or not isinstance(values["arguments"], dict):
        raise ValueError("Choose an independent copy or a pinned reference and valid arguments.")
    keys = {entry["key"] for entry in definition["parameters"]}
    if set(values["arguments"]) - keys:
        raise ValueError("Unknown exposed graph argument.")
    for entry in definition["parameters"]:
        if entry["key"] in values["arguments"]:
            node = next(node for node in graph.nodes if node.id == entry["node_id"])
            original, replacement = node.params[entry["parameter"]], values["arguments"][entry["key"]]
            if type(replacement) is not type(original) and not (type(original) in (int, float) and type(replacement) in (int, float)):
                raise ValueError("Graph argument type does not match the exposed parameter.")
            node.params[entry["parameter"]] = replacement
    if type(values["timeout_ms"]) is not int or not 1 <= values["timeout_ms"] <= 600000:
        raise ValueError("Graph timeout must be 1–600000 milliseconds.")
    if node_type in ("roi_map", "graph_repeat"):
        if [(entry["key"], entry["kind"]) for entry in definition["inputs"] if entry["key"] != "item"] != [("image", "image")]:
            raise ValueError("ROI/repeat body requires image input and may declare item:values.")
        if any(entry["key"] == "item" and entry["kind"] != "values" for entry in definition["inputs"]):
            raise ValueError("The item context input must use values.")
    if node_type == "roi_map":
        if type(values["max_items"]) is not int or not 1 <= values["max_items"] <= 1000:
            raise ValueError("ROI limit must be 1–1000; excessive input is an error, not truncation.")
        if type(values["padding"]) is not int or not 0 <= values["padding"] <= 4096 or values["on_error"] not in ("stop", "collect"):
            raise ValueError("Choose a valid ROI padding and failure policy.")
    if node_type == "graph_repeat":
        if type(values["max_iterations"]) is not int or not 1 <= values["max_iterations"] <= 1000:
            raise ValueError("Iteration limit must be 1–1000.")
        if not any(entry["key"] == "image" and entry["kind"] == "image" for entry in definition["outputs"]):
            raise ValueError("Repeated body requires an image output named image.")
        if values["stop_condition"] is not None:
            from .control_contracts import validate_control_params
            if not isinstance(values["stop_condition"], dict):
                raise ValueError("A stop condition requires a typed value comparison.")
            validate_control_params("condition_value", values["stop_condition"])
            if not any(entry["key"] == "values" and entry["kind"] == "values" for entry in definition["outputs"]):
                raise ValueError("A stop condition requires a body output named values.")
    if compile_body:
        from .compiler import compile_graph_spec
        if not compile_graph_spec(graph).compatible:
            raise ValueError("Exposed arguments produce an invalid nested graph.")
    return values


def composition_ports(node_type, params):
    values = validate_composition_params(node_type, params, compile_body=False)
    if node_type == "graph_input":
        return (), (GraphPortSpec("value", values["kind"], values["name"]),)
    if node_type == "roi_map":
        return (GraphPortSpec("image", "image", "Изображение"), GraphPortSpec("detections", "detections", "Объекты")), (GraphPortSpec("values", "values", "Результаты ROI"),)
    definition = values["definition"]
    inputs = (GraphPortSpec("image", "image", "Изображение"),) if node_type == "graph_repeat" else tuple(
        GraphPortSpec(entry["key"], entry["kind"], entry["label"]) for entry in definition["inputs"])
    return inputs, tuple(GraphPortSpec(entry["key"], entry["kind"], entry["label"]) for entry in definition["outputs"])


def default_definition(node_type="graph_subgraph", *, cv_mode="general"):
    from .catalog import build_graph_node
    from .models import GraphSpec, GraphOutputBinding, new_graph_edge
    source = build_graph_node("source_image", node_id="source", cv_mode=cv_mode)
    output = build_graph_node("result_output", node_id="result", position=(820, 80), cv_mode=cv_mode)
    source.position = (0, 80)
    if node_type == "roi_map":
        operation = build_graph_node("canny", node_id="edges", position=(360, 20), cv_mode=cv_mode)
        condition = build_graph_node("condition_mask", node_id="coverage", position=(360, 300), cv_mode=cv_mode)
        graph = GraphSpec(nodes=[source, operation, condition, output], edges=[
            new_graph_edge("source", "image", "edges", "image"), new_graph_edge("edges", "mask", "coverage", "mask"),
            new_graph_edge("coverage", "values", "result", "values"), new_graph_edge("edges", "mask", "result", "mask")],
            output_binding=GraphOutputBinding(result_node_id="result"), cv_mode=cv_mode)
        outputs = [{"key": kind, "label": label, "kind": kind, "port": kind} for kind, label in (("values", translate(
            "CVMessages",
            "Доля границ",
        )), ("mask", translate(
            "CVMessages",
            "Границы",
        )))]
        parameters = []
    else:
        operation = build_graph_node("preprocess_gamma", node_id="gamma", params={"gamma": 1.1}, position=(380, 80), cv_mode=cv_mode)
        graph = GraphSpec(nodes=[source, operation, output], edges=[new_graph_edge("source", "image", "gamma", "image"),
                         new_graph_edge("gamma", "image", "result", "image")], output_binding=GraphOutputBinding(result_node_id="result"), cv_mode=cv_mode)
        outputs = [{"key": "image", "label": "Изображение", "kind": "image", "port": "image"}]
        parameters = [{"key": "gamma", "label": translate("CVMessages", "Гамма"), "node_id": "gamma", "parameter": "gamma"}]
    return publish_definition(graph, inputs=[{"key": "image", "label": "Изображение", "kind": "image", "node_id": "source"}],
                              outputs=outputs, parameters=parameters, title=translate(
                                  "CVMessages",
                                  "Обработка области",
                              ) if node_type == "roi_map" else translate(
                                  "CVMessages",
                                  "Коррекция изображения",
                              ))
