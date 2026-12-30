from copy import deepcopy

import pytest

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.composition_contracts import (
    copy_definition, default_definition, definition_digest, publish_definition, revise_definition,
    validate_composition_params, validate_definition,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding, GraphSpec, deserialize_graph_spec, graph_spec_layout_payload,
    graph_spec_semantic_digest, new_graph_edge,
)


def _wrapper(definition):
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source"),
                            build_graph_node("graph_subgraph", node_id="nested", params={"definition": definition}),
                            build_graph_node("result_output", node_id="result")],
                      edges=[new_graph_edge("source", "image", "nested", "image"),
                             new_graph_edge("nested", "image", "result", "image")],
                      output_binding=GraphOutputBinding(result_node_id="result"))
    return publish_definition(graph, inputs=[{"key": "image", "label": "Input", "kind": "image", "node_id": "source"}],
                              outputs=[{"node_id": "nested", "key": "image", "label": "Output", "kind": "image", "port": "image"}])


def test_pinned_definition_detects_execution_changes_and_copy_has_independent_identity():
    definition = default_definition()
    changed = deepcopy(definition)
    next(node for node in changed["graph"]["nodes"] if node["id"] == "gamma")["params"]["gamma"] = 2.0
    with pytest.raises(ValueError, match="digest"):
        validate_definition(changed)
    copied = copy_definition(definition)
    assert copied["id"] != definition["id"]
    assert copied["revision"] == 1
    assert copied["digest"] != definition["digest"]
    assert copied["graph"] == definition["graph"]


def test_layout_and_titles_keep_definition_version_and_outer_execution_digest():
    original = default_definition()
    graph = deserialize_graph_spec(original["graph"])
    operation = next(node for node in graph.nodes if node.id == "gamma")
    operation.position = (720, 240)
    operation.title = "Friendly operation label"
    revised = revise_definition(graph, inputs=original["inputs"], outputs=original["outputs"],
                                parameters=original["parameters"], title="New presentation title", previous=original)
    assert revised["id"] == original["id"]
    assert revised["revision"] == original["revision"]
    assert revised["digest"] == original["digest"]
    outer = _outer_spec(original)
    moved = deepcopy(outer)
    moved.nodes[1].params["definition"] = revised
    assert graph_spec_semantic_digest(outer) == graph_spec_semantic_digest(moved)
    assert graph_spec_layout_payload(outer) != graph_spec_layout_payload(moved)
    assert compile_graph_spec(outer).plan_digest == compile_graph_spec(moved).plan_digest


def _outer_spec(definition):
    graph = GraphSpec(nodes=[build_graph_node("source_image", node_id="source"),
                            build_graph_node("graph_subgraph", node_id="nested", params={"definition": definition}),
                            build_graph_node("result_output", node_id="result")],
                      edges=[new_graph_edge("source", "image", "nested", "image"),
                             new_graph_edge("nested", "image", "result", "image")],
                      output_binding=GraphOutputBinding(result_node_id="result"))
    return graph


def test_semantic_revision_and_exposed_arguments_preserve_pinned_definition():
    original = default_definition()
    graph = deserialize_graph_spec(original["graph"])
    next(node for node in graph.nodes if node.id == "gamma").params["gamma"] = 2.0
    revised = revise_definition(graph, inputs=original["inputs"], outputs=original["outputs"],
                                parameters=original["parameters"], title=original["title"], previous=original)
    assert revised["id"] == original["id"]
    assert revised["revision"] == original["revision"] + 1
    assert revised["digest"] != original["digest"]
    params = {"definition": original, "arguments": {"gamma": 1.0}}
    validate_composition_params("graph_subgraph", params)
    assert original["digest"] == definition_digest(original)
    assert next(node for node in original["graph"]["nodes"] if node["id"] == "gamma")["params"]["gamma"] == 1.1
    with pytest.raises(ValueError, match="Unknown exposed"):
        validate_composition_params("graph_subgraph", {"definition": original, "arguments": {"not_exposed": 1.0}})
    with pytest.raises(ValueError, match="type"):
        validate_composition_params("graph_subgraph", {"definition": original, "arguments": {"gamma": True}})


def test_recursion_depth_and_total_node_limits_reject_before_materialization():
    recursive = {"id": "self", "graph": {"nodes": []}}
    recursive["graph"]["nodes"].append({"node_type": "graph_subgraph", "params": {"definition": recursive}})
    with pytest.raises(ValueError, match="Recursive"):
        validate_definition(recursive)
    with pytest.raises(ValueError, match="Recursive"):
        definition_digest(recursive)
    oversized = {"id": "large", "graph": {"nodes": [{"node_type": "noop"}] * 513}}
    with pytest.raises(ValueError, match="node limit"):
        validate_definition(oversized)
    definition = default_definition()
    for _ in range(3):
        definition = _wrapper(definition)
    validate_definition(definition)
    with pytest.raises(ValueError, match="four nesting"):
        _wrapper(definition)


@pytest.mark.parametrize("edit", [
    lambda definition: definition.update(schema="screph.cv.graph_definition.v99"),
    lambda definition: definition.update(revision=True),
    lambda definition: definition["inputs"].append(deepcopy(definition["inputs"][0])),
    lambda definition: definition["outputs"][0].update(kind="mask"),
    lambda definition: definition["parameters"].append(deepcopy(definition["parameters"][0])),
])
def test_schema_interface_identity_and_output_type_errors_are_not_accepted(edit):
    definition = default_definition()
    edit(definition)
    definition["digest"] = definition_digest(definition)
    with pytest.raises(ValueError):
        validate_definition(definition)


def test_repeat_contract_requires_image_feedback_and_values_for_stop_condition():
    with pytest.raises(ValueError, match="image output"):
        validate_composition_params("graph_repeat", {"definition": default_definition("roi_map")})
    with pytest.raises(ValueError, match="values"):
        validate_composition_params("graph_repeat", {"definition": default_definition(),
            "stop_condition": {"path": "/count", "operator": "ge", "expected": 2}})


def test_disabled_producer_is_not_an_invocable_declared_output():
    definition = default_definition()
    next(node for node in definition["graph"]["nodes"] if node["id"] == "gamma")["enabled"] = False
    definition["digest"] = definition_digest(definition)
    with pytest.raises(ValueError, match="enabled producer"):
        validate_definition(definition, compile_body=False)


@pytest.mark.parametrize("operation, parameter", [("python_code", "trusted_code"), ("python_code", "timeout_seconds"), ("ai_request", "allow_image_upload")])
def test_programmable_authority_and_publication_cannot_be_overridden_by_exposed_arguments(operation, parameter):
    from screen_selector.cv.programmable.contracts import default_params, publish_source
    graph = deserialize_graph_spec(default_definition()["graph"])
    params = default_params(operation)
    if operation == "python_code":
        params = publish_source(params, 'def process(inputs):\n    return {"image": inputs["image"]}\n')
    operation_index = next(index for index, node in enumerate(graph.nodes) if node.id == "gamma")
    graph.nodes[operation_index] = build_graph_node(operation, node_id="gamma", params=params)
    produced = graph.nodes[operation_index].outputs[0]
    with pytest.raises(ValueError, match="existing operation parameter"):
        publish_definition(graph,
            inputs=[{"key": "image", "label": "Input", "kind": "image", "node_id": "source"}],
            outputs=[{"node_id": "gamma", "key": "output", "label": "Output", "kind": produced.kind, "port": produced.key}],
            parameters=[{"key": "override", "label": "Override", "node_id": "gamma", "parameter": parameter}])
