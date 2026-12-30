"""Project frozen authoring data through the existing CV compilers."""
from __future__ import annotations

from typing import Any

from .contracts import CVCodeError, CVCodeSubject, CVPortablePlan, MAX_OPERATIONS, canonical_bytes, digest
from .source_registry import OPERATIONS


def _fail(subject: CVCodeSubject, code: str, message: str, node_id: str = ""):
    raise CVCodeError(code, message, subject_id=subject.subject_id, node_id=node_id)


def normalize_source_binding(subject: CVCodeSubject) -> dict[str, Any]:
    value = subject.source_binding
    shape = value.get("shape")
    if not isinstance(shape, list) or len(shape) not in (2, 3) or any(type(v) is not int or v <= 0 for v in shape):
        _fail(subject, "input_shape", "CV code requires the declared positive input image shape.")
    if len(shape) == 3 and shape[2] != 3:
        _fail(subject, "input_channels", "Portable frame input supports GRAY or three-channel BGR.")
    if value.get("dtype") != "uint8":
        _fail(subject, "input_dtype", "Portable frame input requires uint8 pixels.")
    expected_color = "GRAY" if len(shape) == 2 else "BGR"
    if value.get("color_order", value.get("color_space")) != expected_color:
        _fail(subject, "input_color", f"Input color order must explicitly be {expected_color}.")
    if not subject.draft and (not value.get("source_ref") or type(value.get("source_revision")) is not int):
        _fail(subject, "input_identity", "Applied CV code requires its exact source reference and revision.")
    roi = value.get("roi", [0, 0, shape[1], shape[0]])
    if (not isinstance(roi, list) or len(roi) != 4 or any(type(v) is not int for v in roi)
            or min(roi[0], roi[1]) < 0 or min(roi[2], roi[3]) <= 0
            or roi[0] + roi[2] > shape[1] or roi[1] + roi[3] > shape[0]):
        _fail(subject, "input_roi", "ROI must be an integer crop inside the declared source image.")
    if value.get("source_revision", 0) < 0 or value.get("context_revision", 0) < 0:
        _fail(subject, "input_identity", "Source revisions must be non-negative.")
    return {**value, "shape": shape, "dtype": "uint8", "color_order": expected_color, "roi": roi,
            "coordinate_space": value.get("coordinate_space", "source_image_px")}


def _check_operation(subject: CVCodeSubject, operation: dict[str, Any]) -> None:
    step_type = operation["step_type"]
    if step_type not in OPERATIONS:
        _fail(subject, "unsupported_operation", f"Python source delivery does not support {step_type}.", operation["id"])
    if operation.get("changes_geometry"):
        _fail(subject, "unsupported_geometry", "This first delivery supports operations preserving frame geometry.", operation["id"])


def _result_outputs(binding: Any) -> list[dict[str, Any]]:
    return [p.to_dict() for p in binding.payloads if p.channel == "result"]


def compile_subject(subject: CVCodeSubject) -> CVPortablePlan:
    from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
    from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict, PipelineSpec, StepSpec
    from screen_selector.cv.pipeline.compiled_values import materialize_compiled_value
    from screen_selector.cv.methods.core.registry import get_method, get_method_by_step_type

    source = normalize_source_binding(subject)
    config = subject.config
    graph = config.get("advanced_method_flow_spec")
    linear = config.get("linear_pipeline_spec")
    cv_mode = config.get("cv_mode") or subject.recipe.get("cv_mode") or "general"
    run_kind = config.get("run_kind", "")
    operations = []
    omitted_node_ids = []
    if graph and (run_kind == "advanced_method_flow" or not linear):
        from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
        from screen_selector.cv.pipeline.method_graph_ui.execution_scope import collect_dependency_ids
        from screen_selector.cv.pipeline.method_graph_ui.models import deserialize_graph_spec_strict
        spec = deserialize_graph_spec_strict(graph)
        compiled = compile_graph_spec(spec)
        if not compiled.compatible:
            _fail(subject, "incompatible_graph", "; ".join(compiled.issues))
        if compiled.execution_family != "frame":
            _fail(subject, "unsupported_family", "Only stateless frame graphs have portable Python bindings.")
        nodes = {n.node_id: n for n in compiled.nodes}
        binding = compiled.output_binding
        reachable = collect_dependency_ids((binding.result_node_id, binding.preview_node_id), compiled.edges)
        omitted_node_ids = sorted(n.id for n in spec.nodes if n.id not in reachable)
        edges = [e.to_digest_payload() for e in compiled.edges if e.target_node_id in reachable]
        for node_id in compiled.ordered_node_ids:
            if node_id not in reachable:
                continue
            node = nodes[node_id]
            for port in node.inputs:
                if port.multi_input and any(e["target_node_id"] == node_id and e["target_port_key"] == port.key for e in edges):
                    _fail(subject, "unsupported_multi_input",
                          f"Portable Python does not support ordered lists at {node_id}.{port.key}.", node_id)
            if node.role == "method":
                operation = {"id": node_id, "step_type": node.node_type,
                             "params": materialize_compiled_value(node.canonical_params),
                             "role": node.role, "execution_mode": "pipeline",
                             "inputs": [{"key": p.key, "kind": p.kind, "optional": p.optional} for p in node.inputs]}
                _check_operation(subject, operation)
                operations.append(operation)
            elif node.node_type in {"source_image", "result_output", "preview_output", "reroute_image", "reroute_mask", "reroute_contours"}:
                operations.append({"id": node_id, "step_type": node.node_type, "role": node.role, "params": {}})
            else:
                _fail(subject, "unsupported_graph_node", f"Portable graph node {node.node_type} is not registered.", node_id)
        kind = "graph"
        outputs = _result_outputs(compiled.result_binding)
    else:
        if linear:
            spec = deserialize_pipeline_spec_strict(linear)
            kind = "linear"
        else:
            method_key = str(config.get("method_key") or "")
            method = get_method(method_key, cv_mode=cv_mode) or get_method_by_step_type(method_key, cv_mode=cv_mode)
            if method is None or not method.step_type:
                _fail(subject, "unknown_method", f"Configured method {method_key!r} is not registered.")
            if method.pipeline_only:
                _fail(subject, "method_requires_pipeline", f"{method_key} must be represented by its linear or graph specification.")
            params = config.get("single_method_params")
            if not isinstance(params, dict):
                _fail(subject, "missing_params", "Single method config requires single_method_params.")
            spec = PipelineSpec(cv_mode=cv_mode, steps=[StepSpec(id="method", type=method.step_type, params=params)],
                                spec_id="code-subject:" + digest(subject.subject_id.encode())[:24])
            kind = "single"
        compiled = compile_pipeline_spec(spec)
        if not compiled.compatible:
            _fail(subject, "incompatible_pipeline", compiled.issue_message or compiled.issue_code)
        for op in compiled.operations:
            operation = {"id": op.operation_id, "step_type": op.step_type,
                         "params": materialize_compiled_value(op.canonical_params), "role": "method",
                         "execution_mode": "ui" if kind == "single" else "pipeline",
                         "invalidated_after": list(op.invalidated_after)}
            _check_operation(subject, operation)
            operations.append(operation)
        edges = []
        outputs = _result_outputs(compiled.result_binding)
    if not operations or not outputs:
        _fail(subject, "empty_plan", "CV code requires an executable subject and declared result outputs.")
    unsupported_outputs = [p["kind"] for p in outputs if p["kind"] not in {"image", "mask", "contours"}]
    if unsupported_outputs:
        _fail(subject, "unsupported_output", f"Unsupported output kinds: {unsupported_outputs}.")
    prefix = _presentation_prefix(subject, source)
    if len(operations) + len(prefix) > MAX_OPERATIONS:
        _fail(subject, "operation_limit", f"A CV subject supports at most {MAX_OPERATIONS} operations including its presentation.")
    for operation in prefix:
        _check_operation(subject, operation)
    recipe = subject.recipe
    if recipe:
        _validate_recipe_binding(subject, source, compiled, kind, operations)
        for node in recipe.get("nodes", []):
            for step in node.get("steps", []):
                if step.get("settings") or step.get("resources") or step.get("seed") is not None:
                    _fail(subject, "unsupported_execution_resource", "Portable CPU bindings cannot omit declared settings/resources/seed.", node.get("node_id", ""))
        expected_hash = config.get("execution_recipe_hash") or config.get("recipe_hash")
        if expected_hash:
            from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph
            parsed = CVExecutionRecipeGraph.from_dict(recipe)
            if parsed.recipe_hash != expected_hash:
                _fail(subject, "recipe_hash", "Frozen config and execution recipe hash disagree.")
    payload = {"schema_version": "1.1.0", "kind": kind, "compiled_plan_digest": compiled.plan_digest,
               "omitted_node_ids": omitted_node_ids,
               "cv_mode": compiled.cv_mode, "source": source, "operations": operations, "edges": edges,
               "outputs": outputs, "presentation_operations": prefix,
               "recipe_hash": digest(subject.recipe_bytes) if recipe else "", "draft": subject.draft}
    return CVPortablePlan(subject, canonical_bytes(payload), compiled, spec)


def _validate_recipe_binding(subject, source, compiled, kind, operations):
    from screen_selector.cv.methods.core.registry import get_method, get_method_by_step_type
    recipe = subject.recipe
    lineage = recipe.get("lineage", {})
    for binding_key, lineage_key in (("source_ref", "canonical_source_ref"), ("source_revision", "source_revision"),
                                     ("context_revision", "context_revision")):
        if source.get(binding_key, 0) != lineage.get(lineage_key):
            _fail(subject, "recipe_source_binding", "Source identity/revision disagrees with the frozen recipe.")
    inputs = recipe.get("inputs", [])
    if len(inputs) != 1 or inputs[0].get("dtype") != source["dtype"] or inputs[0].get("data_kind") != "image":
        _fail(subject, "recipe_input_binding", "Recipe must describe the same single image input contract.")
    if inputs[0].get("source_ref") != source["source_ref"] or inputs[0].get("source_revision") != source["source_revision"]:
        _fail(subject, "recipe_source_binding", "Recipe input and lineage refer to different sources.")
    if inputs[0].get("shape") not in [source["shape"], [source["roi"][3], source["roi"][2], *source["shape"][2:]]]:
        _fail(subject, "recipe_input_binding", "Recipe input shape disagrees with the declared source or ROI.")
    stored_digest = recipe.get("execution_settings", {}).get("compiled_plan_digest")
    if kind != "single" and stored_digest and stored_digest != compiled.plan_digest:
        _fail(subject, "recipe_plan_binding", "The saved execution plan differs from the configured specification.")
    main_nodes = [n for n in recipe.get("nodes", [])
                  if not n.get("node_id", "").startswith("presentation.") and n.get("node_id") != "presentation"]
    steps = [step for n in main_nodes for step in n.get("steps", [])]
    authored = [op for op in operations if op["role"] == "method"]
    if len(steps) != len(authored):
        _fail(subject, "recipe_operation_binding", "Recipe and configured methods have different operation counts.")
    if kind == "graph":
        by_id = {s["step_id"].removeprefix("main."): s for s in steps}
        steps = [by_id.get(op["id"], {}) for op in authored]
    for op, step in zip(authored, steps):
        key = step.get("method_key", "")
        method = get_method_by_step_type(key, cv_mode=compiled.cv_mode) or get_method(key, cv_mode=compiled.cv_mode)
        if method is None or method.step_type != op["step_type"] or step.get("params") != op["params"]:
            _fail(subject, "recipe_operation_binding", "Configured method parameters differ from the frozen execution recipe.", op["id"])


def _presentation_prefix(subject: CVCodeSubject, source: dict[str, Any]) -> list[dict[str, Any]]:
    recipe = subject.recipe
    nodes = recipe.get("nodes", [])
    crops = [n for n in nodes if n.get("kind") == "roi_crop"]
    derived = bool(recipe.get("lineage", {}).get("input_presentation_id") or source.get("presentation_id"))
    if not derived:
        return []
    if len(crops) != 1:
        _fail(subject, "unresolved_presentation", "Derived input requires one explicit, complete presentation → ROI recipe.")
    rect = crops[0].get("params", {}).get("rect")
    if isinstance(rect, dict):
        rect = [rect.get(k) for k in ("x", "y", "w", "h")]
    if rect != source["roi"]:
        _fail(subject, "roi_binding", "Recipe crop and delivered source ROI disagree.")
    ancestor_nodes = [n for n in nodes if n.get("node_id", "").startswith("presentation.") or n.get("node_id") == "presentation"]
    operations = []
    for node in ancestor_nodes:
        if node.get("kind") in {"source", "identity"}:
            continue
        if node.get("kind") != "presentation_pipeline" or node.get("output_kind") != "image":
            _fail(subject, "unsupported_presentation", "Only an explicit linear image presentation can precede the ROI.", node.get("node_id", ""))
        for step in node.get("steps", []):
            operations.append({"id": "presentation:" + step["step_id"], "step_type": step["method_key"],
                               "params": step["params"], "role": "method", "execution_mode": "pipeline"})
    if not ancestor_nodes:
        _fail(subject, "unresolved_presentation", "The presentation's source lineage is missing.")
    return operations
