import copy
from pathlib import Path

import pytest

from screen_selector.cv.methods.core.types import CVDataKind, CVInputPort, CVMethodDescriptor, CVOutputPort
from screen_selector.cv.result_store.contracts import ConfigSnapshot, CvRunRecord
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage, CVExecutionRecipeBuilder, CVExecutionRecipeEdge, CVExecutionRecipeGraph,
    CVExecutionRecipeInput, CVExecutionRecipeNodeKind, CVExecutionResourceRef,
    CVRecipeInputSource,
)


@pytest.mark.parametrize("text", ["ab", "я", "界"])
def test_binding_budget_measures_canonical_utf8_bytes(text):
    import json
    from screen_selector.cv.authoring_json import MAX_AUTHORING_BYTES
    from screen_selector.cv.deferred_binding import FORMAT, validate_binding

    binding = {
        "format": FORMAT, "mode": "Pipeline", "ui_mode": "pipeline_graph", "cv_mode": "general",
        "params": {}, "pipeline": {}, "graph": {"comment": ""}, "full_image": False,
        "source_ref": "x", "source_sha256": "", "presentation_id": "", "presentation_recipe_hash": "",
    }
    overhead = len(json.dumps(binding, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    repeats, extra = divmod(MAX_AUTHORING_BYTES - overhead, len(text.encode("utf-8")))
    binding["graph"]["comment"] = text * repeats + "x" * extra
    assert validate_binding(binding) == binding
    binding["graph"]["comment"] += "x"
    with pytest.raises(ValueError, match="524289 > 524288"):
        validate_binding(binding)


def _descriptor(key):
    support = "exact_mask" if key == "threshold" else "exact_image"
    output = CVDataKind.MASK if support == "exact_mask" else CVDataKind.IMAGE
    return CVMethodDescriptor(
        key, key, key,
        inputs=(CVInputPort("image", CVDataKind.IMAGE),),
        outputs=(CVOutputPort(output.value, output),),
        presentation_support=support,
    )


def _builder():
    descriptors = {key: _descriptor(key) for key in ("contrast", "threshold")}
    return CVExecutionRecipeBuilder(
        descriptor_resolver=descriptors.get,
        params_normalizer=lambda key, params: {
            name: round(float(value), 2) if isinstance(value, float) else value
            for name, value in sorted(params.items())
        },
    )


def _input():
    return CVExecutionRecipeInput("input", CVRecipeInputSource.CANONICAL_SOURCE, "image", "source.png", 2, 3)


def test_single_and_linear_recipe_roundtrip_preserves_effective_params_and_hash():
    assert "PySide6" not in Path(
        "screen_selector/cv/result_store/execution_recipe.py"
    ).read_text(encoding="utf-8")
    graph = _builder().build_linear(
        recipe_id="recipe-1", cv_mode="general",
        lineage=CVExecutionLineage("source.png", 2, 3), input_contract=_input(),
        steps=(
            {"id": "a", "method_key": "contrast", "params": {"alpha": 1.234}},
            {"id": "b", "method_key": "threshold", "params": {"level": 127}},
        ),
        presentation=True,
    )
    assert graph.nodes[1].steps[0].params["alpha"] == 1.23
    payload = graph.to_dict()
    restored = CVExecutionRecipeGraph.from_dict(payload)
    assert restored.to_dict() == payload
    assert restored.recipe_hash == graph.recipe_hash
    tampered = copy.deepcopy(payload); tampered["nodes"][1]["steps"][0]["params"]["alpha"] = 9
    with pytest.raises(ValueError, match="hash mismatch"):
        CVExecutionRecipeGraph.from_dict(tampered)


def test_derived_recipe_requires_revisions_and_explicit_pipeline_crop_nodes():
    with pytest.raises(ValueError, match="revisions"):
        CVExecutionLineage("source.png", 2, 3, input_presentation_id="p")
    lineage = CVExecutionLineage(
        "source.png", 2, 3, input_presentation_id="p",
        input_material_revision=4, applied_pipeline_revision=5,
    )
    graph = _builder().build_derived_roi_chain(
        recipe_id="derived", cv_mode="general", lineage=lineage,
        canonical_input=_input(),
        presentation_steps=({"method_key": "contrast", "params": {"alpha": 1.1}},),
        roi_rect={"x": 1, "y": 2, "width": 3, "height": 4},
        main_steps=({"method_key": "threshold", "params": {"level": 100}},),
    )
    assert {node.kind for node in graph.nodes} >= {
        CVExecutionRecipeNodeKind.PRESENTATION_PIPELINE,
        CVExecutionRecipeNodeKind.ROI_CROP,
        CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE,
    }


def test_recipe_preserves_json_fields_and_result_contract_keeps_full_recipe():
    params = {"alpha": 1.2, "api_key": "example", "options": {"access_token": "fixture"}}
    graph = _builder().build_single(
        recipe_id="result", cv_mode="general",
        lineage=CVExecutionLineage("source.png", 2, 3), input_contract=_input(),
        method_key="contrast", params=params,
    )
    assert graph.nodes[1].steps[0].params == params
    snapshot = ConfigSnapshot(execution_recipe_graph=graph.to_dict())
    assert ConfigSnapshot.from_dict(snapshot.to_dict()).execution_recipe_graph == graph.to_dict()
    run = CvRunRecord("run", "selection", "single", execution_recipe_ref="recipes/result.json")
    assert CvRunRecord.from_dict(run.to_dict()).execution_recipe_ref == "recipes/result.json"
    from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
    built = build_config_snapshot(
        mode="contrast",
        applied_config={"alpha": 1.2, "execution_recipe_graph": graph.to_dict()},
    )
    assert built.execution_recipe_graph == graph.to_dict()
    assert "execution_recipe_graph" not in built.single_method_params


def test_recipe_graph_missing_upstream_and_cycle_fail_closed():
    graph = _builder().build_single(
        recipe_id="graph", cv_mode="general",
        lineage=CVExecutionLineage("source.png", 2, 3), input_contract=_input(),
        method_key="contrast", params={"alpha": 1.0},
    )
    payload = graph.canonical_dict()
    payload["edges"][0]["source_node_id"] = "missing"
    with pytest.raises(ValueError, match="missing upstream"):
        CVExecutionRecipeGraph.from_dict(payload)
    payload = graph.canonical_dict()
    payload["edges"].append({
        "source_node_id": "pipeline", "source_output": "image",
        "target_node_id": "source", "target_input": "image",
        "input_order": 0,
    })
    with pytest.raises(ValueError, match="cycle"):
        CVExecutionRecipeGraph.from_dict(payload)
    payload = graph.canonical_dict()
    payload["nodes"][1]["input_ids"] = ["pipeline"]
    payload["edges"] = []
    with pytest.raises(ValueError, match="itself"):
        CVExecutionRecipeGraph.from_dict(payload)


def test_linear_and_graph_import_report_same_forbidden_method_reason():
    forbidden = _descriptor("forbidden")
    forbidden = CVMethodDescriptor(
        forbidden.name, forbidden.display_name, forbidden.step_type,
        inputs=forbidden.inputs, outputs=forbidden.outputs,
        presentation_support="none",
    )
    builder = CVExecutionRecipeBuilder(
        descriptor_resolver={"forbidden": forbidden}.get,
        params_normalizer=lambda _key, params: dict(params),
    )
    with pytest.raises(ValueError) as linear:
        builder.build_linear(
            recipe_id="linear", cv_mode="general",
            lineage=CVExecutionLineage("source.png", 1, 1), input_contract=_input(),
            steps=({"method_key": "forbidden", "params": {}},), presentation=True,
        )
    with pytest.raises(ValueError) as graph:
        builder.build_method_graph(
            recipe_id="graph", cv_mode="general",
            lineage=CVExecutionLineage("source.png", 1, 1), inputs=(_input(),),
            nodes=({"node_id": "n", "method_key": "forbidden", "params": {}, "input_ids": ["input"]},),
            edges=(), presentation=True,
        )
    assert str(linear.value).split(":", 1)[0] == str(graph.value).split(":", 1)[0] == "method_not_allowed_for_presentation"


def test_builder_persists_only_declared_settings_resources_and_seed():
    descriptor = CVMethodDescriptor(
        "model", "model", "model",
        inputs=(CVInputPort("image", CVDataKind.IMAGE),),
        outputs=(CVOutputPort("image", CVDataKind.IMAGE),),
        settings_dependency_keys=("cv.scale",),
        resource_requirements=("model",),
        seed_requirement="seed",
    )
    builder = CVExecutionRecipeBuilder(
        descriptor_resolver={"model": descriptor}.get,
        params_normalizer=lambda _key, params: dict(params),
    )
    resource = CVExecutionResourceRef("model", "weights", "sha256:123")
    graph = builder.build_single(
        recipe_id="resource", cv_mode="general",
        lineage=CVExecutionLineage("source.png", 2, 3), input_contract=_input(),
        method_key="model", params={"seed": 42},
        settings_snapshot={"cv.scale": 2, "unrelated": "not persisted"},
        resources={"model": resource},
    )
    step = graph.nodes[1].steps[0]
    assert step.settings == {"cv.scale": 2}
    assert step.resources == (resource,)
    assert step.seed == 42
